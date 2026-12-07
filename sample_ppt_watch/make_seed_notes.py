"""Write the seed notes that the app itself would generate (docs 07 section 6.3).

Run from the repository root:

    .venv/bin/python -m sample_ppt_watch.make_seed_notes

Three files of ``sample_vault/`` are not written by hand but by the app's own
code, so the seed holds exactly what a user would get:

- ``@chernyaeva2023apoe.import``: the BibTeX import (``BatchImportService``,
  ``api:templates.batch`` stamps) of :data:`CHERNYAEVA_BIBTEX` into an empty vault;
- the processed run ``SIM-261112-01``: the ``trajectory_summary`` plugin on its CSV
  and the measurement analyzer's patch (``build_patch``, ``patch_frontmatter``);
- the lineage canvas: ``build_lineage_canvas`` of the whole simulation lineage, as
  ``POST /api/canvas/export-lineage`` writes it.

The import and the canvas need a throwaway app context (a temporary vault, state
and profile folder that are deleted afterwards); nothing outside them is written.
``backend/tests/test_sample_data.py`` recomputes all three and compares bytes.
"""

import hashlib
import sys
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import yaml

from backend.app_context import AppContext, build_context
from backend.core.batch_import import BatchImportService, BatchPreviewStore
from backend.core.jsoncanvas import build_lineage_canvas, dumps_canvas
from backend.core.lineage_service import LineageFilter, LineageService
from backend.core.note_file import PatchValue, parse_note, patch_frontmatter
from backend.core.profile_model import (
    AnalysisDef,
    AnalysisPluginDef,
    EntityDef,
    ProfileSnapshot,
)
from backend.plugin_api import AnalysisContext, AnalysisResult, JsonValue
from backend.plugin_runner import load_plugin_module, plugin_class
from backend.settings import build_settings
from backend.workers.measurement_analyzer import build_patch

REPO_ROOT: Final = Path(__file__).resolve().parents[1]
SAMPLE_VAULT_DIR: Final = REPO_ROOT / "sample_vault"
RAW_DATA_DIR: Final = REPO_ROOT / "sample_raw_data"
PPT_WATCH_DIR: Final = REPO_ROOT / "sample_ppt_watch"
PROFILE_ID: Final = "computational-sim"
PROFILE_DIR: Final = REPO_ROOT / "profiles" / PROFILE_ID
PROFILE_FILE: Final = PROFILE_DIR / "profile.yaml"
PLUGINS_DIRNAME: Final = "plugins"
PLUGIN_SUFFIX: Final = ".py"
PLUGIN_MODULE_PREFIX: Final = "md_seed_plugin_"
NOTE_SUFFIX: Final = ".md"
INDEX_READY_TIMEOUT_S: Final = 120.0
MD_RUN_KIND: Final = "md"
"""The ``kind`` of the sample runs; it selects their analysis plugin."""

CHERNYAEVA_BIBTEX: Final = (
    "@article{chernyaeva2023apoe,\n"
    "  author = {Chernyaeva, Larisa and Ratti, Giorgio and\n"
    "            Teirilä, Laura and Fudo, Satoshi and Rankka, Uni and\n"
    "            Pelkonen, Anssi and Korhonen, Paula and\n"
    "            Leskinen, Katarzyna and Keskitalo, Salla and\n"
    "            Salokas, Kari and Gkolfinopoulou, Christina and\n"
    "            Crompton, Katrina E. and Javanainen, Matti and\n"
    "            Happonen, Lotta and Varjosalo, Markku and Malm, Tarja and\n"
    "            Leinonen, Ville and Chroni, Angeliki and\n"
    "            Saavalainen, Päivi and Meri, Seppo and\n"
    "            Kajander, Tommi and Wollman, Adam J. M. and\n"
    "            Nissilä, Eija and Haapasalo, Karita},\n"
    "  title = {Reduced binding of {apoE4} to complement factor {H} promotes\n"
    "           amyloid-beta oligomerization and neuroinflammation},\n"
    "  journal = {EMBO Reports},\n"
    "  year = {2023},\n"
    "  volume = {24},\n"
    "  number = {7},\n"
    "  pages = {e56467},\n"
    "  doi = {10.15252/embr.202256467},\n"
    "  url = {https://doi.org/10.15252/embr.202256467},\n"
    "}\n"
).encode()
"""The paper's BibTeX entry, author list as registered with Crossref for the DOI."""
LITERATURE_IMPORT_REL: Final = "40_Literature/@chernyaeva2023apoe.import.md"

PROCESSED_RUN_REL: Final = "25_Sim_Runs/SIM-261112-01.md"

LINEAGE_CANVAS_REL: Final = "90_Dashboards/Simulation lineage.canvas"
LINEAGE_TYPES: Final = (
    "codebase",
    "sim_protocol",
    "system",
    "sim_input",
    "sim_run",
    "sim_analysis",
)


# --- the profile and its analysis plugin ----------------------------------------------


def load_profile(profile_file: Path = PROFILE_FILE) -> ProfileSnapshot:
    """The built-in ``computational-sim`` profile as the registry models it."""
    return ProfileSnapshot.model_validate(
        yaml.safe_load(profile_file.read_text(encoding="utf-8"))
    )


def analysis_of(profile: ProfileSnapshot) -> tuple[AnalysisDef, AnalysisPluginDef]:
    """The analysis definition and its one plugin for ``md`` runs."""
    assert profile.analysis is not None, profile.id
    [plugin] = [p for p in profile.analysis_plugins if MD_RUN_KIND in p.when]
    return profile.analysis, plugin


def field_types(entity: EntityDef) -> dict[str, str]:
    """Field key -> declared type, as the vault writer hands them to the patcher."""
    return {field.key: field.type for field in entity.fields}


def run_plugin(
    plugin: AnalysisPluginDef,
    *,
    note_name: str,
    properties: Mapping[str, JsonValue],
    data_path: Path,
    output_dir: Path,
) -> AnalysisResult:
    """Run the plugin file in this process with the profile's params."""
    plugin_file = PROFILE_DIR / PLUGINS_DIRNAME / f"{plugin.module}{PLUGIN_SUFFIX}"
    digest = hashlib.sha256(plugin_file.read_bytes()).hexdigest()
    module = load_plugin_module(
        f"{PLUGIN_MODULE_PREFIX}{plugin.module}", plugin_file, digest
    )
    context = AnalysisContext(
        note_name=note_name,
        note_type=str(properties.get("type")),
        selector=str(properties.get("kind")),
        data_path=data_path,
        properties=properties,
        params=dict(plugin.params),
        output_dir=output_dir,
    )
    return plugin_class(module)().run(context)


def processed_run_text(text: str, note_name: str, output_dir: Path) -> str:
    """``text`` with the analyzer's patch for a fresh plugin run on its CSV."""
    profile = load_profile()
    analysis, plugin = analysis_of(profile)
    properties: dict[str, JsonValue] = {
        prop.key: prop.value for prop in parse_note(text).properties
    }
    result = run_plugin(
        plugin,
        note_name=note_name,
        properties=properties,
        data_path=RAW_DATA_DIR / str(properties[analysis.data_path_field]),
        output_dir=output_dir,
    )
    patch: dict[str, PatchValue] = build_patch(analysis, plugin, result)[0]
    types = field_types(profile.entities[analysis.entity])
    return patch_frontmatter(text, patch, types=types)


# --- a throwaway app ------------------------------------------------------------------


@contextmanager
def scratch_context(work: Path, *, seed: bool) -> Iterator[AppContext]:
    """An app context over ``work``; the vault is seeded from the sample if asked."""
    folders = {name: work / name for name in ("vault", "state", "user_profiles")}
    for folder in folders.values():
        folder.mkdir(parents=True)
    settings = build_settings(
        {
            "VAULT_PATH": str(folders["vault"]),
            "STATE_PATH": str(folders["state"]),
            "USER_PROFILES_PATH": str(folders["user_profiles"]),
            "RAW_DATA_PATH": str(RAW_DATA_DIR),
            "PPT_WATCH_PATH": str(PPT_WATCH_DIR),
            "WATCH_MODE": "poll",
            "SEED_SAMPLE_VAULT": "true" if seed else "false",
            "ACTIVE_PROFILE": PROFILE_ID,
        }
    )
    ctx = build_context(settings)
    try:
        ctx.start_index()
        if not ctx.wait_index_ready(INDEX_READY_TIMEOUT_S):
            raise RuntimeError("the index of the scratch vault did not get ready")
        yield ctx
    finally:
        ctx.close()


def literature_import_text(work: Path) -> str:
    """The note the BibTeX import of :data:`CHERNYAEVA_BIBTEX` creates."""
    with scratch_context(work, seed=False) as ctx:
        assert ctx.indexer is not None and ctx.writer is not None
        service = BatchImportService(
            registry=ctx.registry,
            knap=ctx.knap,
            indexer=ctx.indexer,
            writer=ctx.writer,
            store=BatchPreviewStore.for_state(ctx.settings.state_path),
            raw_root=ctx.settings.raw_data_path,
        )
        preview = service.preview(None, CHERNYAEVA_BIBTEX, format="bibtex")
        result = service.commit(preview.job_id)
        if result.created != [LITERATURE_IMPORT_REL]:
            raise RuntimeError(f"unexpected import result: {result.to_dict()}")
        path = ctx.settings.vault_path / LITERATURE_IMPORT_REL
        return path.read_text(encoding="utf-8")


def lineage_canvas_text(work: Path) -> str:
    """The lineage export of every simulation note of the seed (05 5.4)."""
    with scratch_context(work, seed=True) as ctx:
        assert ctx.indexer is not None
        graph = LineageService(ctx.indexer, ctx.registry).graph(
            LineageFilter(types=LINEAGE_TYPES, include_ppt=False)
        )
        if graph.truncated or not graph.nodes:
            raise RuntimeError("the seed lineage graph is empty or cut")
        return dumps_canvas(build_lineage_canvas(graph, None))


# --- writing the seed -----------------------------------------------------------------


def write_text(rel: str, text: str, vault_root: Path = SAMPLE_VAULT_DIR) -> Path:
    path = vault_root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def main(argv: Sequence[str] | None = None) -> int:
    """Rewrite the three generated files of ``sample_vault/``."""
    del argv  # no options
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        run_path = SAMPLE_VAULT_DIR / PROCESSED_RUN_REL
        run_text = processed_run_text(
            run_path.read_text(encoding="utf-8"),
            run_path.name.removesuffix(NOTE_SUFFIX),
            work,
        )
        print(f"wrote {write_text(PROCESSED_RUN_REL, run_text)}")
        import_text = literature_import_text(work / "import")
        print(f"wrote {write_text(LITERATURE_IMPORT_REL, import_text)}")
        canvas_text = lineage_canvas_text(work / "canvas")
        print(f"wrote {write_text(LINEAGE_CANVAS_REL, canvas_text)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
