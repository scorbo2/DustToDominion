"""Unit tests for the resource loader: the flat, ordered search path
(spec 03: Resource scanning, stage 7).

Search path contract: the implicit ``resources/`` directory inside the
game directory (always searched first, not an error if missing), then
each configured ``location`` entry in config order - directories are
scanned recursively for supported extensions, ``.pak`` files are loaded
as packages. A location entry that does not exist, cannot be read, or
is a file without the ``.pak`` extension raises ``ResourceLoadError``;
an existing but empty directory is silently skipped. Later resources
override earlier ones by ID (with a log warning); a scan that finds no
resource anywhere raises ``NoResourcesFoundError``.
"""
from __future__ import annotations

import json
import os
import re
import wave
import zipfile
from pathlib import Path

import pygame
import pytest
from loguru import logger

from dtd import game_constants, resource_loader
from dtd.errors import (
    MissingRequiredResourceError,
    NoResourcesFoundError,
    ResourceLoadError,
    UnsupportedResourceVersionError,
)
from dtd.game_config import ResourcesConfig
from dtd.pak import (
    MANIFEST_ENTRY,
    compute_sha256,
    create_pak,
    xor_bytes,
)
from dtd.resource_loader import ResourceLoader

# chmod-based permission tests are meaningless when running as root (Unix) or
# on a platform without os.geteuid (e.g. Windows); skip in both cases. The
# guard must not call os.geteuid() unguarded - it is evaluated at collection
# time and would raise AttributeError on Windows, failing the whole module.
_SKIP_PERMISSION_TESTS = not hasattr(os, "geteuid") or os.geteuid() == 0


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake game directory.

    Patches ``game_directory()`` to the test's temp dir so these tests
    never touch (or depend on) the real repo layout.
    """
    monkeypatch.setattr(resource_loader, "game_directory", lambda: tmp_path)
    return tmp_path


def _write_png(
    path: Path, color: tuple[int, int, int] = (10, 20, 30)
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    surface = pygame.Surface((4, 4))
    surface.fill(color)
    pygame.image.save(surface, str(path))


def _write_translucent_png(
    path: Path, rgba: tuple[int, int, int, int] = (255, 0, 0, 128)
) -> None:
    """A PNG with a genuine alpha channel (per-pixel alpha 128)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    surface = pygame.Surface((4, 4), pygame.SRCALPHA)
    surface.fill(rgba)
    pygame.image.save(surface, str(path))


def _png_color(surface: pygame.Surface) -> pygame.Color:
    """The fill color of a surface written by ``_write_png``."""
    return surface.get_at((0, 0))


def _write_wav(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(22050)
        handle.writeframes(b"\x00\x00" * 220)  # 10 ms of silence


def _write_ttf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # pygame ships a genuine TrueType font with the package. Copying it is
    # the cheapest hermetic way to obtain a valid .ttf fixture.
    bundled_font = Path(pygame.__file__).parent / "freesansbold.ttf"
    path.write_bytes(bundled_font.read_bytes())


def _standard_tree(root: Path) -> dict[str, Path]:
    """A small valid resource tree with one of every resource type.

    Returns {resource_id: path} for later assertions.
    """
    files = {
        "graphics/ships/viper.png": root / "graphics/ships/viper.png",
        "audio/sfx/boom.wav": root / "audio/sfx/boom.wav",
        "audio/music/theme.wav": root / "audio/music/theme.wav",
        "data/NPC_dialog/frank.txt": root / "data/NPC_dialog/frank.txt",
        "data/ship_stats.json": root / "data/ship_stats.json",
        "fonts/ui_font.ttf": root / "fonts/ui_font.ttf",
    }
    for path in files.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    _write_png(files["graphics/ships/viper.png"])
    _write_wav(files["audio/sfx/boom.wav"])
    _write_wav(files["audio/music/theme.wav"])
    files["data/NPC_dialog/frank.txt"].write_text("Hello, grandma.", encoding="utf-8")
    files["data/ship_stats.json"].write_text(json.dumps({"hull": 100}), encoding="utf-8")
    _write_ttf(files["fonts/ui_font.ttf"])
    return files


def _make_pak(source_dir: Path, pak_path: Path) -> None:
    """Package ``source_dir`` into ``pak_path`` (spec 03: The pak format).

    Tests that load the pak write it NEXT TO (not inside) the source
    tree, so the pak never contaminates the packaged content.
    """
    pak_path.parent.mkdir(parents=True, exist_ok=True)
    create_pak(source_dir, pak_path)


def _make_pak_with_manifest(
    pak_path: Path, manifest: dict, entries: dict[str, bytes]
) -> None:
    """Hand-build a pak with an arbitrary manifest dict and raw entry bytes.

    ``create_pak`` refuses to package invalid resources and always writes a
    well-formed manifest, so the manifest-error tests (missing/unsupported
    version, duplicate IDs, invalid resources) need this hand-built form.
    Entry bytes are XOR-encrypted like the real format.
    """
    pak_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(pak_path, "w") as zf:
        zf.writestr(MANIFEST_ENTRY, json.dumps(manifest))
        for entry_name, raw_bytes in entries.items():
            zf.writestr(entry_name, xor_bytes(raw_bytes))


def _manifest_for(entries: dict[str, bytes], version: str | None = "1.0") -> dict:
    """A manifest dict for ``_make_pak_with_manifest`` (hashes of encrypted bytes)."""
    resource_entries = [
        {"id": entry_name, "sha256": compute_sha256(xor_bytes(raw_bytes))}
        for entry_name, raw_bytes in entries.items()
    ]
    manifest: dict = {"resources": resource_entries}
    if version is not None:
        manifest["version"] = version
    return manifest


def _make_text_file(root: Path, resource_id: str, content: str) -> Path:
    """One UTF-8 text resource under ``root`` (cheap to package: no mixer).

    Returns the file's path; the resource's ID is ``resource_id``.
    """
    path = root / resource_id
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _log_records(level: str) -> tuple[list[str], int]:
    """Capture log lines at ``level``; returns (records, sink_id)."""
    records: list[str] = []
    sink_id = logger.add(lambda message: records.append(str(message)), level=level)
    return records, sink_id


class TestSearchPath:
    """The flat ordered search path (spec 03: Resource scanning)."""

    def test_load_withValidResourcesTreeAndEmptyConfig_shouldLoadEveryResourceType(
        self, project: Path, mixer_ready: None, font_ready: None
    ) -> None:
        # GIVEN a game dir whose implicit resources/ holds one of each type:
        files = _standard_tree(project / "resources")

        # WHEN the loader runs with an empty resources config:
        loader = ResourceLoader()
        loader.load(ResourcesConfig())

        # THEN each getter returns the decoded object under its relative ID:
        assert isinstance(
            loader.get_image_resource("graphics/ships/viper.png"), pygame.Surface
        )
        assert isinstance(loader.get_sfx_resource("audio/sfx/boom.wav"), pygame.mixer.Sound)
        assert loader.get_music_resource("audio/music/theme.wav") == files[
            "audio/music/theme.wav"
        ].read_bytes()
        assert loader.get_text_resource("data/NPC_dialog/frank.txt") == "Hello, grandma."
        assert loader.get_json_resource("data/ship_stats.json") == {"hull": 100}
        assert isinstance(
            loader.get_font_resource("fonts/ui_font.ttf", 24), pygame.font.Font
        )

    def test_load_withMissingResourcesDirAndValidLocation_shouldSucceed(
        self, project: Path
    ) -> None:
        # GIVEN no resources/ dir at all, but a location holding a resource:
        extra = project / "extra_assets"
        _make_text_file(extra, "note.txt", "from location")

        # WHEN the loader runs:
        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(extra)]))

        # THEN the missing implicit dir is not an error and the location's
        # resource is loaded (spec 03: not an error if resources/ is absent):
        assert loader.get_text_resource("note.txt") == "from location"

    def test_load_withEmptyResourcesDirAndNoLocations_shouldRaiseNoResourcesFound(
        self, project: Path
    ) -> None:
        (project / "resources").mkdir()
        with pytest.raises(NoResourcesFoundError):
            ResourceLoader().load(ResourcesConfig())

    def test_load_withNoResourcesDirAndNoLocations_shouldRaiseNoResourcesFound(
        self, project: Path
    ) -> None:
        with pytest.raises(NoResourcesFoundError):
            ResourceLoader().load(None)

    def test_load_withOnlyUnsupportedExtensions_shouldRaiseNoResourcesFound(
        self, project: Path
    ) -> None:
        # A directory full of .doc files contains no VALID resources.
        resources = project / "resources"
        resources.mkdir()
        (resources / "notes.doc").write_text("not a resource", encoding="utf-8")
        with pytest.raises(NoResourcesFoundError):
            ResourceLoader().load(None)

    def test_load_resourcesDirIsScannedEvenWhenNotListedInConfig(
        self, project: Path
    ) -> None:
        # GIVEN resources/ plus a location that does NOT mention it:
        _write_png(project / "resources/graphics/base.png")
        extra = project / "extra"
        _make_text_file(extra, "note.txt", "extra")

        # WHEN the loader runs with only the extra dir configured:
        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(extra)]))

        # THEN the implicit resources/ dir was scanned anyway (spec 03:
        # always implied, never needs listing):
        assert loader.get_image_resource("graphics/base.png") is not None
        assert loader.get_text_resource("note.txt") == "extra"

    def test_load_withRelativeLocation_shouldResolveAgainstGameDirectory(
        self, project: Path
    ) -> None:
        # GIVEN a bare (relative) location entry; pytest's CWD is the repo
        # root, so CWD-relative resolution would find nothing:
        extra = project / "extra_assets"
        _make_text_file(extra, "note.txt", "relative")

        # WHEN the loader runs with the bare name:
        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=["extra_assets"]))

        # THEN the file is loaded under its location-relative ID:
        assert loader.get_text_resource("note.txt") == "relative"

    def test_load_withEmptyLocationDirectory_shouldBeSkippedSilently(
        self, project: Path
    ) -> None:
        # GIVEN a valid resources/ dir and an existing-but-empty location:
        _write_png(project / "resources/graphics/base.png")
        (project / "empty_dir").mkdir()

        # WHEN the loader runs, capturing WARNING logs:
        records, sink_id = _log_records("WARNING")
        try:
            loader = ResourceLoader()
            loader.load(ResourcesConfig(location=[str(project / "empty_dir")]))
        finally:
            logger.remove(sink_id)

        # THEN the empty dir is silently skipped (spec 03) - no error, no
        # warning, and the rest of the scan succeeded:
        assert loader.get_image_resource("graphics/base.png") is not None
        assert records == []

    def test_load_withNonExistentLocation_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # Spec 03 stage 7: a location entry must exist; the old silent
        # tolerance is gone.
        _write_png(project / "resources/graphics/base.png")
        with pytest.raises(ResourceLoadError, match="does not exist"):
            ResourceLoader().load(
                ResourcesConfig(location=[str(project / "does_not_exist")])
            )

    def test_load_withLocationFileWithoutPakExtension_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # An existing file that is not a .pak is a ResourceLoadError
        # (spec 03: Resource scanning).
        _write_png(project / "resources/graphics/base.png")
        stray = project / "notes.txt"
        stray.write_text("not a package", encoding="utf-8")
        with pytest.raises(ResourceLoadError, match="without the .pak extension"):
            ResourceLoader().load(ResourcesConfig(location=[str(stray)]))

    @pytest.mark.skipif(
        _SKIP_PERMISSION_TESTS,
        reason="directory permission checks are bypassed (root) or N/A (no os.geteuid, e.g. Windows)",
    )
    def test_load_withUnreadableLocationDirectory_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # Spec 03: a directory that cannot be read is a ResourceLoadError.
        # (Implementation note from the spec: as root, chmod 000 would not
        # produce an unreadable directory, hence the skipif.)
        _write_png(project / "resources/graphics/base.png")
        unreadable = project / "no_read"
        _make_text_file(unreadable, "note.txt", "inaccessible")
        unreadable.chmod(0o000)
        try:
            with pytest.raises(ResourceLoadError, match="could not read resource directory"):
                ResourceLoader().load(
                    ResourcesConfig(location=[str(unreadable)])
                )
        finally:
            unreadable.chmod(0o755)

    def test_load_withDirectoryNamedPakExtension_shouldBeTreatedAsDirectory(
        self, project: Path
    ) -> None:
        # Spec 03: Edge cases - extensions only classify files; a directory
        # named resources.pak is scanned as a directory.
        _write_png(project / "resources/graphics/base.png")
        directory_named_pak = project / "resources.pak"
        _make_text_file(directory_named_pak, "note.txt", "i am a directory")

        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(directory_named_pak)]))

        assert loader.get_text_resource("note.txt") == "i am a directory"


class TestPakLocations:
    """``.pak`` files as explicit location entries (spec 03: Resource
    scanning / The pak format)."""

    def test_load_withValidPakLocation_shouldLoadEveryResourceType(
        self, project: Path, mixer_ready: None, font_ready: None
    ) -> None:
        # GIVEN a package with one of each resource type, listed as a
        # location entry (and no resources/ dir at all):
        tree = project / "assets"
        files = _standard_tree(tree)
        _make_pak(tree, project / "game_assets.pak")

        # WHEN the loader runs:
        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(project / "game_assets.pak")]))

        # THEN each getter returns the decoded object under its pak ID:
        assert isinstance(
            loader.get_image_resource("graphics/ships/viper.png"), pygame.Surface
        )
        assert isinstance(loader.get_sfx_resource("audio/sfx/boom.wav"), pygame.mixer.Sound)
        assert loader.get_music_resource("audio/music/theme.wav") == files[
            "audio/music/theme.wav"
        ].read_bytes()
        assert loader.get_text_resource("data/NPC_dialog/frank.txt") == "Hello, grandma."
        assert loader.get_json_resource("data/ship_stats.json") == {"hull": 100}
        assert isinstance(
            loader.get_font_resource("fonts/ui_font.ttf", 24), pygame.font.Font
        )

    def test_load_withPakInsideDirectoryLocation_shouldNotBeAutoDiscovered(
        self, project: Path
    ) -> None:
        # GIVEN a directory location that CONTAINS a pak (the old
        # distribution mode auto-scanned directories for *.pak files; the
        # flat search path does not - each package must be its own entry):
        _write_png(project / "resources/graphics/base.png")
        tree = project / "addon"
        _make_text_file(tree, "addon.txt", "addon data")
        _make_pak(tree, project / "addon_paks/addon.pak")

        # WHEN only the containing directory is listed:
        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=["addon_paks"]))

        # THEN the pak is skipped (wrong extension for a directory scan)
        # and none of its resources are loaded:
        assert loader.get_image_resource("graphics/base.png") is not None
        assert loader.get_text_resource("addon.txt") is None

    def test_load_withManifestJsonInDirectoryLocation_shouldLoadAsJsonResource(
        self, project: Path
    ) -> None:
        # Spec 03: Edge cases - the reserved manifest.json name applies to
        # package entries only; in a directory it is just a Json resource.
        _write_png(project / "resources/graphics/base.png")
        location = project / "assets"
        _make_text_file(location, "manifest.json", '{"note": "not a package manifest"}')

        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(location)]))

        assert loader.get_json_resource("manifest.json") == {
            "note": "not a package manifest"
        }

    def test_load_withPakMissingManifestVersion_shouldRaiseUnsupportedResourceVersionError(
        self, project: Path
    ) -> None:
        # Spec 03: Manifest errors - no version field is fatal.
        _write_png(project / "resources/graphics/base.png")
        entries = {"note.txt": b"hello"}
        _make_pak_with_manifest(
            project / "no_version.pak", _manifest_for(entries, version=None), entries
        )
        with pytest.raises(UnsupportedResourceVersionError, match="version"):
            ResourceLoader().load(
                ResourcesConfig(location=[str(project / "no_version.pak")])
            )

    def test_load_withPakUnsupportedManifestVersion_shouldRaiseUnsupportedResourceVersionError(
        self, project: Path
    ) -> None:
        # Spec 03: any version other than the supported one is fatal.
        _write_png(project / "resources/graphics/base.png")
        entries = {"note.txt": b"hello"}
        _make_pak_with_manifest(
            project / "future.pak", _manifest_for(entries, version="9.9"), entries
        )
        with pytest.raises(UnsupportedResourceVersionError, match="unsupported version"):
            ResourceLoader().load(
                ResourcesConfig(location=[str(project / "future.pak")])
            )

    def test_load_withDuplicateIdsInSamePak_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # Spec 03: two entries in the SAME manifest with the same ID.
        _write_png(project / "resources/graphics/base.png")
        raw = b"hello"
        manifest = {
            "version": game_constants.PAK_MANIFEST_VERSION,
            "resources": [
                {"id": "note.txt", "sha256": compute_sha256(xor_bytes(raw))},
                {"id": "note.txt", "sha256": compute_sha256(xor_bytes(raw))},
            ],
        }
        _make_pak_with_manifest(project / "dupe.pak", manifest, {"note.txt": raw})
        with pytest.raises(ResourceLoadError, match="duplicate ID"):
            ResourceLoader().load(ResourcesConfig(location=[str(project / "dupe.pak")]))

    def test_load_withZeroBytePakLocation_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # Spec 03: "a zero-byte package file is always considered an error":
        _write_png(project / "resources/graphics/base.png")
        (project / "empty.pak").write_bytes(b"")
        with pytest.raises(ResourceLoadError, match="empty"):
            ResourceLoader().load(ResourcesConfig(location=[str(project / "empty.pak")]))

    def test_load_withNotAZipPakLocation_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        _write_png(project / "resources/graphics/base.png")
        (project / "bad.pak").write_bytes(b"this is not a zip file at all")
        with pytest.raises(ResourceLoadError, match="valid pak"):
            ResourceLoader().load(ResourcesConfig(location=[str(project / "bad.pak")]))

    def test_load_withPakMissingManifest_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # A pak with no manifest.json entry at all (spec 03: Manifest).
        _write_png(project / "resources/graphics/base.png")
        pak_path = project / "no_manifest.pak"
        with zipfile.ZipFile(pak_path, "w") as zf:
            zf.writestr("note.txt", xor_bytes(b"hello"))
        with pytest.raises(ResourceLoadError, match="manifest"):
            ResourceLoader().load(ResourcesConfig(location=[str(pak_path)]))

    @pytest.mark.skipif(
        _SKIP_PERMISSION_TESTS,
        reason="file permission checks are bypassed (root) or N/A (no os.geteuid, e.g. Windows)",
    )
    def test_load_withUnreadablePakLocation_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # Spec 03: an existing .pak that cannot be read is a
        # ResourceLoadError (see the unreadable-directory note above).
        _write_png(project / "resources/graphics/base.png")
        tree = project / "tree"
        _make_text_file(tree, "note.txt", "hello")
        pak_path = project / "locked.pak"
        _make_pak(tree, pak_path)
        pak_path.chmod(0o000)
        try:
            with pytest.raises(ResourceLoadError, match="could not read package file"):
                ResourceLoader().load(ResourcesConfig(location=[str(pak_path)]))
        finally:
            pak_path.chmod(0o644)


class TestOverrides:
    """Later resources override earlier ones by ID (spec 03: Resource
    scanning - the intended override mechanism)."""

    def test_load_withSameIdInLaterDirectoryLocation_shouldKeepLaterResourceAndWarn(
        self, project: Path
    ) -> None:
        # GIVEN the spec's example: resources/graphics/test.png shipped in
        # the game dir, and a location /some/path/ containing
        # graphics/test.png (same computed ID, different pixels):
        _write_png(project / "resources/graphics/test.png", color=(1, 2, 3))
        override_dir = project / "some_path"
        _write_png(override_dir / "graphics/test.png", color=(200, 201, 202))

        # WHEN the location is listed (it is scanned after resources/),
        # capturing WARNING logs:
        records, sink_id = _log_records("WARNING")
        try:
            loader = ResourceLoader()
            loader.load(ResourcesConfig(location=[str(override_dir)]))
        finally:
            logger.remove(sink_id)

        # THEN the shipped resource was dropped in favor of the override...
        surface = loader.get_image_resource("graphics/test.png")
        assert _png_color(surface) == pygame.Color(200, 201, 202, 255)
        # ...and the replacement was reported as a warning:
        assert any("duplicate" in record.lower() for record in records)

    def test_load_withSameIdInLaterPakLocation_shouldKeepPakResource(
        self, project: Path
    ) -> None:
        # The override works across source types: a pak entry replaces a
        # resource loaded from the implicit resources/ directory.
        _write_png(project / "resources/graphics/test.png", color=(1, 2, 3))
        tree = project / "pak_source"
        _write_png(tree / "graphics/test.png", color=(200, 201, 202))
        _make_pak(tree, project / "override.pak")

        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(project / "override.pak")]))

        surface = loader.get_image_resource("graphics/test.png")
        assert _png_color(surface) == pygame.Color(200, 201, 202, 255)

    def test_load_withSameIdInTwoLocations_shouldFollowConfigOrderNotAlphabeticalOrder(
        self, project: Path
    ) -> None:
        # GIVEN two location dirs holding the same ID, where config order
        # and alphabetical order DISAGREE (the old stage-4 rule scanned
        # paks alphabetically; the flat search path follows config order):
        _write_png(project / "resources/graphics/test.png", color=(1, 2, 3))
        z_dir = project / "z_first_in_config"
        _write_png(z_dir / "graphics/test.png", color=(100, 0, 0))
        a_dir = project / "a_second_in_config"
        _write_png(a_dir / "graphics/test.png", color=(0, 0, 200))

        # WHEN z_dir is listed FIRST and a_dir second:
        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(z_dir), str(a_dir)]))

        # THEN the config-order-later entry (a_dir) wins, proving the scan
        # order is the config array, not the alphabet:
        surface = loader.get_image_resource("graphics/test.png")
        assert _png_color(surface) == pygame.Color(0, 0, 200, 255)

    def test_load_withExplicitResourcesDirLocation_shouldNotDoubleLoadOrWarn(
        self, project: Path
    ) -> None:
        # Spec 03: location: ["resources/"] is equivalent to an empty list,
        # so the implicit scan must not be repeated (a second scan would
        # log a spurious override warning for every single resource).
        _write_png(project / "resources/graphics/base.png")
        loader = ResourceLoader()
        records, sink_id = _log_records("WARNING")
        try:
            loader.load(ResourcesConfig(location=["resources/"]))
        finally:
            logger.remove(sink_id)

        assert loader.get_image_resource("graphics/base.png") is not None
        assert records == []

    def test_load_withFourLoadsAndOneOverride_shouldLogInfoSummaryWithNetTotalAndOverrideCounts(
        self, project: Path
    ) -> None:
        # GIVEN a scan that loads 4 resources in total, exactly 1 of which
        # replaces an earlier one (spec 03: startup summary log - the net
        # count in memory is the headline, "Loaded 32 resources total
        # (including 8 overrides)" style):
        _write_png(project / "resources/graphics/test.png", color=(1, 2, 3))
        _make_text_file(project / "resources", "notes/shipped.txt", "shipped")
        override_dir = project / "some_path"
        _write_png(override_dir / "graphics/test.png", color=(200, 201, 202))
        _make_text_file(override_dir, "notes/new.txt", "brand new")

        # WHEN the scan runs, capturing INFO logs:
        records, sink_id = _log_records("INFO")
        try:
            loader = ResourceLoader()
            loader.load(ResourcesConfig(location=[str(override_dir)]))
        finally:
            logger.remove(sink_id)

        # THEN exactly one summary line reports the net distinct count (3,
        # not the 4 raw loads) and the override count within it (1):
        summaries = [record for record in records if "override" in record.lower()]
        assert len(summaries) == 1
        assert re.search(
            r"loaded 3 resource\(s\) total \(including 1 override\(s\)\)",
            summaries[0],
        )


class TestMusicVsSoundEffect:
    def test_withAudioUnderAudioMusic_shouldBeCachedAsRawBytes(
        self, project: Path, mixer_ready: None
    ) -> None:
        # GIVEN a wav file whose ID starts with audio/music/:
        _write_wav(project / "resources/audio/music/theme.wav")

        # WHEN the loader runs:
        loader = ResourceLoader()
        loader.load(None)

        # THEN it is music: raw bytes, and NOT served as a sound effect
        # (spec 03: Distinguishing music from sound effects):
        assert isinstance(loader.get_music_resource("audio/music/theme.wav"), bytes)
        assert loader.get_sfx_resource("audio/music/theme.wav") is None

    def test_withAudioOutsideAudioMusic_shouldBeCachedAsSound(
        self, project: Path, mixer_ready: None
    ) -> None:
        # GIVEN a wav file outside audio/music/:
        _write_wav(project / "resources/audio/sfx/boom.wav")

        # WHEN the loader runs:
        loader = ResourceLoader()
        loader.load(None)

        # THEN it is a sound effect: a Sound object, not music bytes:
        assert isinstance(loader.get_sfx_resource("audio/sfx/boom.wav"), pygame.mixer.Sound)
        assert loader.get_music_resource("audio/sfx/boom.wav") is None

    def test_withAudioUnderSimilarlyNamedDir_shouldBeSoundEffect(
        self, project: Path, mixer_ready: None
    ) -> None:
        # The music prefix is exactly "audio/music/" - "audio/musicbox/"
        # must NOT match (the trailing slash matters).
        _write_wav(project / "resources/audio/musicbox/loop.wav")

        loader = ResourceLoader()
        loader.load(None)

        assert isinstance(loader.get_sfx_resource("audio/musicbox/loop.wav"), pygame.mixer.Sound)
        assert loader.get_music_resource("audio/musicbox/loop.wav") is None


class TestFontResource:
    """The font consumer API (spec 03: Consumer API)."""

    def test_getFontResource_withValidFontIdFromDirectory_shouldReturnFontAtRequestedSize(
        self, project: Path, font_ready: None
    ) -> None:
        # Spec 03: "A valid .ttf font file can be loaded as a resource,
        # either from a resource directory or from a .pak file" - the
        # directory leg:
        _write_ttf(project / "resources/fonts/ui.ttf")

        loader = ResourceLoader()
        loader.load(None)

        assert isinstance(loader.get_font_resource("fonts/ui.ttf", 24), pygame.font.Font)

    def test_getFontResource_withValidFontIdFromPak_shouldReturnFontAtRequestedSize(
        self, project: Path, font_ready: None
    ) -> None:
        # The .pak leg of the same spec sentence:
        tree = project / "assets"
        _write_ttf(tree / "fonts/ui.ttf")
        _make_pak(tree, project / "game_assets.pak")

        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(project / "game_assets.pak")]))

        assert isinstance(loader.get_font_resource("fonts/ui.ttf", 24), pygame.font.Font)

    def test_getFontResource_withMissingId_shouldReturnNone(
        self, project: Path, font_ready: None
    ) -> None:
        # Spec 03: "Return None if the given ID is not present":
        _write_ttf(project / "resources/fonts/ui.ttf")
        loader = ResourceLoader()
        loader.load(None)

        assert loader.get_font_resource("fonts/nope.ttf", 24) is None

    def test_getFontResource_withWrongTypeId_shouldReturnNone(
        self, project: Path, font_ready: None
    ) -> None:
        # Spec 03: "Return None if the given ID identifies a resource of the
        # wrong type" - an image ID must not yield a font:
        _write_ttf(project / "resources/fonts/ui.ttf")
        _write_png(project / "resources/graphics/ship.png")
        loader = ResourceLoader()
        loader.load(None)

        assert loader.get_font_resource("graphics/ship.png", 24) is None

    def test_getFontResource_withSameIdAndSize_shouldReturnCachedFont(
        self, project: Path, font_ready: None
    ) -> None:
        # Spec 03: repeated requests for the same font at the same size are
        # served the cached copy:
        _write_ttf(project / "resources/fonts/ui.ttf")
        loader = ResourceLoader()
        loader.load(None)

        first = loader.get_font_resource("fonts/ui.ttf", 24)
        second = loader.get_font_resource("fonts/ui.ttf", 24)

        assert first is second

    def test_getFontResource_withDifferentSizes_shouldReturnDistinctFonts(
        self, project: Path, font_ready: None
    ) -> None:
        # The cache is keyed by (id, size): different sizes are different
        # Font objects:
        _write_ttf(project / "resources/fonts/ui.ttf")
        loader = ResourceLoader()
        loader.load(None)

        small = loader.get_font_resource("fonts/ui.ttf", 12)
        large = loader.get_font_resource("fonts/ui.ttf", 24)

        assert small is not large

    def test_load_withZeroByteTtfInPak_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # Spec 03: "A zero-byte .ttf font file is rejected as invalid,
        # regardless of where it was loaded from" - the .pak leg (built by
        # hand, since create_pak refuses to package invalid resources):
        entries = {"fonts/empty.ttf": b""}
        _make_pak_with_manifest(
            project / "empty_font.pak", _manifest_for(entries), entries
        )
        with pytest.raises(ResourceLoadError, match="fonts/empty.ttf"):
            ResourceLoader().load(
                ResourcesConfig(location=[str(project / "empty_font.pak")])
            )

    def test_load_withBadHeaderTtfInPak_shouldRaiseResourceLoadError(
        self, project: Path
    ) -> None:
        # The magic-number header check applies to pak entries too (spec 03:
        # Notes for font validation):
        entries = {"fonts/bad.ttf": b"this is not a ttf at all"}
        _make_pak_with_manifest(
            project / "bad_font.pak", _manifest_for(entries), entries
        )
        with pytest.raises(ResourceLoadError, match="fonts/bad.ttf"):
            ResourceLoader().load(
                ResourcesConfig(location=[str(project / "bad_font.pak")])
            )


class TestThemeAndFontIdListing:
    """The theme/font id accessors (spec 03: Consumer API, as amended by
    spec 08: Title Screen)."""

    def test_getThemeResourceIds_withNoThemeResources_shouldReturnOnlyTheSentinel(
        self, project: Path
    ) -> None:
        # GIVEN a resource tree with no themes/ directory at all:
        _make_text_file(project / "resources", "note.txt", "no themes here")

        loader = ResourceLoader()
        loader.load(None)

        # THEN the sentinel alone is returned - the list is never empty
        # (spec 08), so chooser clients need no "nothing available" case:
        assert loader.get_theme_resource_ids() == [
            game_constants.DEFAULT_THEME_DISPLAY_VALUE
        ]

    def test_getFontResourceIds_withNoFontResources_shouldReturnOnlyTheSentinel(
        self, project: Path
    ) -> None:
        # GIVEN a resource tree with no fonts/ directory at all:
        _make_text_file(project / "resources", "note.txt", "no fonts here")

        loader = ResourceLoader()
        loader.load(None)

        assert loader.get_font_resource_ids() == [
            game_constants.DEFAULT_FONT_DISPLAY_VALUE
        ]

    def test_getThemeResourceIds_withNestedThemes_shouldReturnAllSortedSentinelFirst(
        self, project: Path
    ) -> None:
        # GIVEN theme jsons at the top of themes/ AND nested several
        # directories deep (recursive search, spec 08), written out of
        # order and with mixed case to pin the casefold sort:
        resources = project / "resources"
        _make_text_file(resources, "themes/Zulu.json", "{}")
        _make_text_file(resources, "themes/alpha.json", "{}")
        _make_text_file(resources, "themes/Beta.json", "{}")
        _make_text_file(resources, "themes/long/path/matrix.json", "{}")
        # Decoys: JSON outside themes/ and non-JSON inside themes/ must
        # NOT be listed (prefix AND suffix filter):
        _make_text_file(resources, "data/ship_stats.json", '{"hull": 100}')
        _make_text_file(resources, "themes/notes.txt", "not a theme")

        loader = ResourceLoader()
        loader.load(None)

        # THEN every themes/*.json id is listed sorted by full id
        # (casefold), with the sentinel forced to the front:
        assert loader.get_theme_resource_ids() == [
            game_constants.DEFAULT_THEME_DISPLAY_VALUE,
            "themes/alpha.json",
            "themes/Beta.json",
            "themes/long/path/matrix.json",
            "themes/Zulu.json",
        ]

    def test_getFontResourceIds_withNestedFonts_shouldReturnAllSortedSentinelFirst(
        self, project: Path
    ) -> None:
        # GIVEN fonts at the top of fonts/ AND nested deep, out of order
        # and mixed case (recursive search, casefold sort - spec 08):
        resources = project / "resources"
        _write_ttf(resources / "fonts/Sahara.ttf")
        _write_ttf(resources / "fonts/iceland.ttf")
        _write_ttf(resources / "fonts/long/path/sahara.ttf")
        # Decoy: a valid .ttf OUTSIDE fonts/ is a loadable font resource
        # but is not offered - the fonts/ prefix is the convention:
        _write_ttf(resources / "misc/elsewhere.ttf")

        loader = ResourceLoader()
        loader.load(None)

        assert loader.get_font_resource_ids() == [
            game_constants.DEFAULT_FONT_DISPLAY_VALUE,
            "fonts/iceland.ttf",
            "fonts/long/path/sahara.ttf",
            "fonts/Sahara.ttf",
        ]


class TestLanguageIdListing:
    """The language id accessor (spec 03: Consumer API, added by
    spec 16: Language support) - non-recursive, lowercase-only, and
    deliberately WITHOUT the sentinel the theme/font listers lead with.
    """

    def test_getLanguageResourceIds_withNoLanguageResources_shouldReturnEmptyList(
        self, project: Path
    ) -> None:
        # GIVEN a resource tree with no languages/ directory at all:
        _make_text_file(project / "resources", "note.txt", "no languages here")

        loader = ResourceLoader()
        loader.load(None)

        # THEN an EMPTY list - unlike themes/fonts there is no leading
        # sentinel (spec 03): the shipped game always ships
        # languages/en-us.json as a required resource, and
        # LanguageManager.get_languages guarantees the default itself
        # (spec 16):
        assert loader.get_language_resource_ids() == []

    def test_getLanguageResourceIds_withMixedTree_shouldReturnFlatLowercaseJsonSorted(
        self, project: Path
    ) -> None:
        # GIVEN valid languages written out of order, plus every class
        # of entry the spec excludes:
        resources = project / "resources"
        _make_text_file(resources, "languages/fr-be.json", "{}")
        _make_text_file(resources, "languages/en-us.json", "{}")
        _make_text_file(resources, "languages/de-at.json", "{}")
        # Non-recursive: a nested candidate is NOT a language:
        _make_text_file(resources, "languages/long/path/de-ch.json", "{}")
        # Uppercase filenames are silently rejected (spec 03):
        _make_text_file(resources, "languages/de-AT.json", "{}")
        _make_text_file(resources, "languages/EN-us.json", "{}")
        # Case-variant extension never even becomes a resource:
        _make_text_file(resources, "languages/spice.Json", "{}")
        # Decoys: Json elsewhere, non-Json under languages/:
        _make_text_file(resources, "data/ship_stats.json", '{"hull": 100}')
        _make_text_file(resources, "languages/notes.txt", "not a language")

        loader = ResourceLoader()
        loader.load(None)

        # THEN only the flat, all-lowercase, .json entries remain,
        # sorted by full id (casefold), no sentinel:
        assert loader.get_language_resource_ids() == [
            "languages/de-at.json",
            "languages/en-us.json",
            "languages/fr-be.json",
        ]


class TestExtensionFiltering:
    def test_withUnsupportedExtensions_shouldSkipThemSilently(
        self, project: Path
    ) -> None:
        # GIVEN one valid resource plus files with unsupported or
        # case-variant extensions (spec 03: e.g. LetterToMyGrandma.doc, .JPG):
        _write_png(project / "resources/graphics/ok.png")
        resources = project / "resources"
        (resources / "LetterToMyGrandma.doc").write_text("dear grandma", encoding="utf-8")
        (resources / "UPPER.PNG").write_bytes(b"definitely not a png")
        (resources / "no_extension").write_text("nothing", encoding="utf-8")

        # WHEN the loader runs, capturing WARNING logs:
        records, sink_id = _log_records("WARNING")
        try:
            loader = ResourceLoader()
            loader.load(None)
        finally:
            logger.remove(sink_id)

        # THEN the bad files are skipped with NO log warning (spec 03:
        # "silent skip") and nothing is loaded for them:
        assert loader.get_text_resource("LetterToMyGrandma.doc") is None
        assert loader.get_image_resource("UPPER.PNG") is None
        assert not any("LetterToMyGrandma" in record for record in records)


class TestLoadFailures:
    def test_withZeroByteWav_shouldRaiseResourceLoadError(
        self, project: Path, mixer_ready: None
    ) -> None:
        # Spec 03 names a zero-byte wav as the canonical failure case.
        path = project / "resources/audio/sfx/empty.wav"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"")

        with pytest.raises(ResourceLoadError, match="audio/sfx/empty.wav"):
            ResourceLoader().load(None)

    def test_withCorruptPng_shouldRaiseResourceLoadError(self, project: Path) -> None:
        path = project / "resources/graphics/corrupt.png"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"this is not a png at all")

        with pytest.raises(ResourceLoadError, match="graphics/corrupt.png"):
            ResourceLoader().load(None)

    def test_withNonUtf8Text_shouldRaiseResourceLoadError(self, project: Path) -> None:
        path = project / "resources/data/bad_encoding.txt"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"\xff\xfe\xfa broken")

        with pytest.raises(ResourceLoadError, match="data/bad_encoding.txt"):
            ResourceLoader().load(None)

    def test_withInvalidJson_shouldRaiseResourceLoadError(self, project: Path) -> None:
        path = project / "resources/data/broken.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")

        with pytest.raises(ResourceLoadError, match="data/broken.json"):
            ResourceLoader().load(None)

    def test_withZeroByteTtf_shouldRaiseResourceLoadError(self, project: Path) -> None:
        # Spec 03: "A zero-byte .ttf file is automatically invalid":
        path = project / "resources/fonts/empty.ttf"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"")

        with pytest.raises(ResourceLoadError, match="fonts/empty.ttf"):
            ResourceLoader().load(None)

    def test_withBadHeaderTtf_shouldRaiseResourceLoadError(self, project: Path) -> None:
        # Spec 03: Notes for font validation - the magic-number header check
        # rejects this payload even though pygame's Font constructor would
        # silently accept it via the default-font fallback:
        path = project / "resources/fonts/bad.ttf"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"this is not a ttf at all")

        with pytest.raises(ResourceLoadError, match="fonts/bad.ttf"):
            ResourceLoader().load(None)

    def test_withFirstBadResource_shouldStopBeforeLaterOnes(
        self, project: Path, mixer_ready: None
    ) -> None:
        # GIVEN files whose sorted IDs put the corrupt one first (spec 03:
        # the first unparseable resource ends the process):
        data = project / "resources/data"
        data.mkdir(parents=True)
        (data / "01_corrupt.json").write_text("{broken", encoding="utf-8")
        (data / "02_fine.json").write_text("{}", encoding="utf-8")

        # WHEN loading hits the corrupt file first:
        loader = ResourceLoader()
        with pytest.raises(ResourceLoadError):
            loader.load(None)

        # THEN nothing after it was loaded:
        assert loader.get_json_resource("data/02_fine.json") is None


#: The shipped master list, captured at import time (collection runs
#: before any fixture): the autouse ``no_required_resources_by_default``
#: fixture empties the live constant for every test, so the pin test
#: below must read the value from before the wipe.
_SHIPPED_REQUIRED_RESOURCE_IDS = game_constants.REQUIRED_RESOURCE_IDS


class TestRequiredResources:
    """Required resource ids must resolve at startup (spec 03: Required
    resources, stage 8).

    The autouse conftest fixture empties ``game_constants.REQUIRED_RESOURCE_IDS``
    around every test; these tests reassign the constant explicitly to
    exercise the gate.
    """

    def test_shippedRequiredResourceIds_shouldMatchSpec03MasterList(self) -> None:
        # Spec 03 owns the master list; this pins the code half of it
        # (game_constants.REQUIRED_RESOURCE_IDS) so an ad-hoc edit to
        # the constant - a typo, a deletion, a "temporary" emptying -
        # fails the suite instead of silently disabling the startup
        # gate. When a spec 03 amendment changes the master list,
        # update this assertion in the same change, never the other
        # way around. (Whether every shipped id actually SHIPS as an
        # asset - loose file or .pak - is a separate canary, deferred
        # until required-resource packaging is finalized.) The
        # default language resource joined the list on 2026-11-03 per
        # spec 16: Language support.
        assert _SHIPPED_REQUIRED_RESOURCE_IDS == frozenset(
            {game_constants.UI_DEFAULT_FONT, game_constants.UI_DEFAULT_LANGUAGE}
        )

    def test_load_withRequiredIdMissingFromSearchPath_shouldRaiseMissingRequiredResourceError(
        self, project: Path, mixer_ready: None, font_ready: None
    ) -> None:
        # GIVEN the UI default font alone (one entry of the shipped
        # master list) and the standard tree - which carries
        # fonts/ui_font.ttf but NOT fonts/Audiowide-Regular.ttf:
        game_constants.REQUIRED_RESOURCE_IDS = frozenset(
            {game_constants.UI_DEFAULT_FONT}
        )
        _standard_tree(project / "resources")

        # WHEN the loader runs,
        # THEN startup is refused, naming the missing id:
        with pytest.raises(
            MissingRequiredResourceError, match="fonts/Audiowide-Regular\\.ttf"
        ):
            ResourceLoader().load(None)

    def test_load_withRequiredIdPresentInResourcesDir_shouldSucceed(
        self, project: Path, mixer_ready: None, font_ready: None
    ) -> None:
        # GIVEN a required id the implicit resources/ tree does carry:
        game_constants.REQUIRED_RESOURCE_IDS = frozenset({"fonts/ui_font.ttf"})
        _standard_tree(project / "resources")

        # WHEN the loader runs,
        # THEN the gate passes silently:
        ResourceLoader().load(None)

    def test_load_withNoResourcesAtAllAndRequiredIds_shouldRaiseNoResourcesFoundNotMissing(
        self, project: Path
    ) -> None:
        # Spec 03: the required check comes AFTER the NoResourcesFoundError
        # check - no resources at all is the more serious error. (The
        # implicit resources/ dir exists but holds nothing.)
        game_constants.REQUIRED_RESOURCE_IDS = frozenset({"fonts/whatever.ttf"})
        (project / "resources").mkdir()

        with pytest.raises(NoResourcesFoundError):
            ResourceLoader().load(None)

    def test_load_withRequiredIdPresentOnlyInPakLocation_shouldSucceed(
        self, project: Path
    ) -> None:
        # Spec 03: the resolution path is unimportant - a pak satisfies
        # the requirement just as well as resources/.
        game_constants.REQUIRED_RESOURCE_IDS = frozenset({"graphics/pak_only.png"})
        _write_png(project / "resources/graphics/other.png")
        tree = project / "pak_source"
        _write_png(tree / "graphics/pak_only.png")
        _make_pak(tree, project / "extras.pak")

        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(project / "extras.pak")]))

        assert isinstance(
            loader.get_image_resource("graphics/pak_only.png"), pygame.Surface
        )

    def test_load_withRequiredIdInBothDirAndPak_shouldSucceedAndKeepPakVersion(
        self, project: Path
    ) -> None:
        # Spec 03: an id present in BOTH sources is not an error - the
        # override rules decide the winner (later location wins), and the
        # gate only cares that the id resolves at all.
        game_constants.REQUIRED_RESOURCE_IDS = frozenset({"graphics/test.png"})
        _write_png(project / "resources/graphics/test.png", color=(1, 2, 3))
        tree = project / "pak_source"
        _write_png(tree / "graphics/test.png", color=(200, 201, 202))
        _make_pak(tree, project / "override.pak")

        loader = ResourceLoader()
        loader.load(ResourcesConfig(location=[str(project / "override.pak")]))

        surface = loader.get_image_resource("graphics/test.png")
        assert _png_color(surface) == pygame.Color(200, 201, 202, 255)

    def test_load_withMissingRequiredIds_shouldListAllInAlphabeticalOrder(
        self, project: Path
    ) -> None:
        # GIVEN three missing required ids written in scrambled order
        # (spec 03: enumerate ALL missing ids, sorted alphabetically by
        # full id - not fail-fast on the first). Note the sort is on the
        # FULL id string: "fonts/..." precedes "graphics/..." because
        # 'f' < 'g', regardless of the filenames' own alphabetical order.
        game_constants.REQUIRED_RESOURCE_IDS = frozenset(
            {"graphics/zebra.png", "fonts/mid.ttf", "graphics/alpha.png"}
        )
        data = project / "resources/data"
        data.mkdir(parents=True)
        (data / "present.txt").write_text("one valid resource", encoding="utf-8")

        with pytest.raises(MissingRequiredResourceError) as excinfo:
            ResourceLoader().load(None)

        # THEN all three are listed, in full-id alphabetical order:
        message = str(excinfo.value)
        assert (
            message.index("fonts/mid.ttf")
            < message.index("graphics/alpha.png")
            < message.index("graphics/zebra.png")
        )


#: The shipped registry, captured at import time (collection runs before
#: any fixture), following the ``_SHIPPED_REQUIRED_RESOURCE_IDS``
#: precedent: pin tests read the shipped value, never a fixture-swapped
#: one.
_SHIPPED_RESOURCE_ID_PREFIXES = dict(game_constants.RESOURCE_ID_PREFIXES)


class TestResourceIdPrefixes:
    """The sanctioned prefix registry (spec 03: Resource prefixes,
    amendment 2026-12-02, dev stage 13).

    Prefixes are a discoverability convention, never a gate: misprefixed
    resources still load and stay reachable by direct id. These pins keep
    the code half (the registry and every hard-coded resource id) in sync
    with the doc half (the master list in spec 03).
    """

    def test_shippedPrefixRegistry_shouldMatchSpec03MasterList(self) -> None:
        # Spec 03 owns the master list; this pins the code half so an
        # ad-hoc registry edit - a typo, a dropped prefix, a renamed key -
        # fails the suite. This is a literal transcription of the doc's
        # "Resource prefixes" list: when a spec 03 amendment changes the
        # master list, update this assertion in the same change, never the
        # other way around.
        assert _SHIPPED_RESOURCE_ID_PREFIXES == {
            "sound effects (game)": "audio/sfx/",
            "sound effects (UI)": "audio/ui/",
            "speech": "audio/speech/",
            "music": "audio/music/",
            "language support files": "languages/",
            "themes": "themes/",
            "fonts": "fonts/",
            "images": "graphics/",
            "ships": "ships/",
            "NPC files": "npc/",
        }

    def _hardCodedResourceIdCases(self) -> list[tuple[str, str, str]]:
        """(label, resource id, sanctioned prefix) for every hard-coded
        resource id in game_constants.py, via an explicit mapping of
        constant to expected prefix (spec 03: Testing).

        Expected prefixes come from the live registry; the
        registry-vs-doc pin above keeps the registry honest, so this
        stays a pure id-vs-prefix check. REQUIRED_RESOURCE_IDS reads the
        import-time capture because the autouse conftest fixture empties
        the live constant around every test.
        """
        prefixes = game_constants.RESOURCE_ID_PREFIXES
        cases: list[tuple[str, str, str]] = [
            ("UI_SFX_HOVER", game_constants.UI_SFX_HOVER,
             prefixes["sound effects (UI)"]),
            ("UI_SFX_ACCEPT", game_constants.UI_SFX_ACCEPT,
             prefixes["sound effects (UI)"]),
            ("UI_DEFAULT_FONT", game_constants.UI_DEFAULT_FONT,
             prefixes["fonts"]),
            ("UI_DEFAULT_LANGUAGE", game_constants.UI_DEFAULT_LANGUAGE,
             prefixes["language support files"]),
            ("OPTIONS_SCREEN_TEST_GAME_SFX",
             game_constants.OPTIONS_SCREEN_TEST_GAME_SFX,
             prefixes["sound effects (game)"]),
            ("OPTIONS_SCREEN_TEST_UI_SFX", game_constants.OPTIONS_SCREEN_TEST_UI_SFX,
             prefixes["sound effects (UI)"]),
            ("OPTIONS_SCREEN_TEST_SPEECH", game_constants.OPTIONS_SCREEN_TEST_SPEECH,
             prefixes["speech"]),
        ]
        for name, ids, purpose in (
            ("TITLE_SCREEN_MUSIC_IDS", game_constants.TITLE_SCREEN_MUSIC_IDS,
             "music"),
            ("TITLE_SCREEN_BACKGROUND_IMAGE_IDS",
             game_constants.TITLE_SCREEN_BACKGROUND_IMAGE_IDS, "images"),
            ("OPTIONS_SCREEN_MUSIC_IDS", game_constants.OPTIONS_SCREEN_MUSIC_IDS,
             "music"),
            ("OPTIONS_SCREEN_BACKGROUND_IMAGE_IDS",
             game_constants.OPTIONS_SCREEN_BACKGROUND_IMAGE_IDS, "images"),
        ):
            cases += [
                (f"{name}[{index}]", resource_id, prefixes[purpose])
                for index, resource_id in enumerate(ids)
            ]
        for resource_id in _SHIPPED_REQUIRED_RESOURCE_IDS:
            if resource_id == game_constants.UI_DEFAULT_FONT:
                purpose = "fonts"
            elif resource_id == game_constants.UI_DEFAULT_LANGUAGE:
                purpose = "language support files"
            else:
                pytest.fail(
                    f"REQUIRED_RESOURCE_IDS gained an unmapped member "
                    f"{resource_id!r}: extend the explicit conformance "
                    "mapping (and its purpose) in this test, per spec 03: "
                    "Testing"
                )
            cases.append(("REQUIRED_RESOURCE_IDS", resource_id, prefixes[purpose]))
        return cases

    def test_shippedHardCodedResourceIds_shouldCarrySanctionedPrefixForTheirPurpose(
        self,
    ) -> None:
        # GIVEN every hard-coded resource id in game_constants.py and the
        # sanctioned prefix its purpose demands,
        # WHEN each id is checked against its prefix,
        # THEN every id carries the sanctioned prefix (a new constant
        # added with the wrong prefix fails here, by name):
        for label, resource_id, prefix in self._hardCodedResourceIdCases():
            assert resource_id.startswith(prefix), (
                f"{label} = {resource_id!r} does not carry the sanctioned "
                f"prefix {prefix!r} (spec 03: Resource prefixes)"
            )

    def test_loadWithUnsanctionedPrefix_shouldRemainReachableByDirectIdOnly(
        self, project: Path
    ) -> None:
        # GIVEN a Json resource packaged under a custom, unsanctioned
        # prefix:
        _make_text_file(project / "resources", "wrong/prefix/mytheme.json", "{}")

        # WHEN the loader runs,
        loader = ResourceLoader()
        loader.load(None)

        # THEN direct id access still serves it (misprefixing is not an
        # error - spec 03: Resource prefixes),
        assert loader.get_json_resource("wrong/prefix/mytheme.json") == {}
        # BUT no enumeration helper lists it (undiscoverability is the
        # only consequence of ignoring the prefix):
        assert "wrong/prefix/mytheme.json" not in loader.get_theme_resource_ids()


class TestConvertedImages:
    """``get_converted_image`` (spec 03: Consumer API, dev stage 9): the
    loader centralizes the display-pixel-format copies that keep every
    window-bound blit on SDL's fast path, while ``get_image_resource``
    keeps handing out the raw decoder surface. Formats are exercised
    with real PNG files written into the temp project - the same decode
    path production uses."""

    def _loadedImageLoader(self, project: Path) -> ResourceLoader:
        """A loader over an image-only implicit ``resources/`` dir
        (opaque ``graphics/opaque.png`` + alpha ``graphics/alpha.png``)."""
        _write_png(project / "resources" / "graphics" / "opaque.png", (10, 20, 30))
        _write_translucent_png(
            project / "resources" / "graphics" / "alpha.png", (255, 0, 0, 128)
        )
        loader = ResourceLoader()
        loader.load(ResourcesConfig())
        return loader

    def test_get_converted_image_withUnknownId_shouldReturnNone(self) -> None:
        # GIVEN a loader that has never loaded anything:
        loader = ResourceLoader()

        # THEN an absent image id returns None, exactly like
        # get_image_resource (spec 03: Consumer API):
        assert loader.get_image_resource("graphics/nope.png") is None
        assert loader.get_converted_image("graphics/nope.png") is None

    def test_get_converted_image_withTextResourceId_shouldReturnNone(
        self, project: Path
    ) -> None:
        # GIVEN a loaded text resource and no image under that id:
        _make_text_file(project / "resources", "data/notes.txt", "no image here")
        loader = ResourceLoader()
        loader.load(ResourcesConfig())

        # THEN the wrong-type lookup returns None here too (spec 03):
        assert loader.get_converted_image("data/notes.txt") is None

    def test_get_converted_image_withNoVideoMode_shouldReturnRawSurfaceUncachedAndNotRaise(
        self, project: Path
    ) -> None:
        # GIVEN a loaded image and no video mode anywhere (the startup
        # window of time: resources load before the window opens):
        loader = self._loadedImageLoader(project)
        raw = loader.get_image_resource("graphics/opaque.png")

        # WHEN converted copies are requested twice, the call must not
        # raise (pygame's convert would),
        first = loader.get_converted_image("graphics/opaque.png")
        second = loader.get_converted_image("graphics/opaque.png")

        # THEN both calls return the raw surface, and the fallback is
        # NOT cached (a later window must still get a converted copy):
        assert first is raw
        assert second is raw

    def test_get_converted_image_withOpaqueForeignImageAndVideoMode_shouldReturnDisplayFormatCopy(
        self, project: Path
    ) -> None:
        # GIVEN an open window and a loaded opaque PNG:
        display = pygame.display.set_mode((16, 16))
        loader = self._loadedImageLoader(project)
        raw = loader.get_image_resource("graphics/opaque.png")
        assert raw.get_masks()[:3] != display.get_masks()[:3], (
            "the dummy driver surface already matches the PNG format; "
            "this test cannot detect the regression it guards"
        )

        # WHEN a converted copy is requested,
        converted = loader.get_converted_image("graphics/opaque.png")

        # THEN it is a copy in the display's exact format, colors
        # preserved, and the raw store is untouched:
        assert converted is not raw
        assert converted.get_bitsize() == display.get_bitsize()
        assert converted.get_masks() == display.get_masks()
        assert converted.get_at((0, 0))[:3] == (10, 20, 30)
        assert loader.get_image_resource("graphics/opaque.png") is raw

    def test_get_converted_image_withPerPixelAlphaSourceAndVideoMode_shouldKeepAlphaAndBlendIdentically(
        self, project: Path
    ) -> None:
        # GIVEN an open window and a loaded PNG with per-pixel alpha 128:
        display = pygame.display.set_mode((16, 16))
        loader = self._loadedImageLoader(project)
        raw = loader.get_image_resource("graphics/alpha.png")
        assert raw.get_flags() & pygame.SRCALPHA, (
            "the PNG round trip lost its alpha channel; the test setup is broken"
        )

        # WHEN a converted copy is requested,
        converted = loader.get_converted_image("graphics/alpha.png")

        # THEN it took the convert_alpha() path (SRCALPHA kept, display
        # RGB masks) and blends onto black exactly like the raw source:
        assert converted.get_flags() & pygame.SRCALPHA
        assert converted.get_masks()[:3] == display.get_masks()[:3]

        def blend(surface: pygame.Surface) -> tuple[int, int, int]:
            target = pygame.Surface((4, 4))
            target.fill((0, 0, 0))
            target.blit(surface, (0, 0))
            return target.get_at((0, 0))[:3]

        assert blend(converted) == blend(raw) == (128, 0, 0)

    def test_get_converted_image_withSecondRequestOfSameIdAndVideoMode_shouldReturnIdenticalCachedCopy(
        self, project: Path
    ) -> None:
        # GIVEN an open window and a loaded image:
        pygame.display.set_mode((16, 16))
        loader = self._loadedImageLoader(project)

        # WHEN the same id is requested twice,
        first = loader.get_converted_image("graphics/opaque.png")
        second = loader.get_converted_image("graphics/opaque.png")

        # THEN the cache serves the identical object (spec 03: cached
        # per id, like the font cache):
        assert second is first

    def test_get_converted_image_withVideoModeAppearingAfterAFallbackRequest_shouldServeConvertedCopyAfterwards(
        self, project: Path
    ) -> None:
        # GIVEN a first request made before any window exists (raw
        # fallback, uncached),
        loader = self._loadedImageLoader(project)
        raw = loader.get_image_resource("graphics/opaque.png")
        assert loader.get_converted_image("graphics/opaque.png") is raw

        # WHEN a video mode shows up and the same id is requested again,
        display = pygame.display.set_mode((16, 16))
        converted = loader.get_converted_image("graphics/opaque.png")

        # THEN the converted copy finally takes over:
        assert converted is not raw
        assert converted.get_masks() == display.get_masks()

    def test_get_converted_image_withConversionErrorAndVideoModeActive_shouldWarnWithActualErrorAndReturnRawSurfaceUncached(
        self, project: Path
    ) -> None:
        class _ConvertAlwaysFails(pygame.Surface):
            """A surface whose conversion fails the way a wedged SDL
            allocation would - a real failure with a video mode up,
            which the startup diagnosis must not mask (spec 03 dev
            stage 11)."""

            # convert_alpha exists so an SRCALPHA store entry would
            # fail the same way; this test's poison is opaque.
            def convert(self) -> pygame.Surface:
                raise pygame.error("simulated SDL convert failure")

            def convert_alpha(self) -> pygame.Surface:
                raise pygame.error("simulated SDL convert_alpha failure")

        # GIVEN an open window and a store entry whose convert raises,
        pygame.display.set_mode((16, 16))
        loader = self._loadedImageLoader(project)
        poison = _ConvertAlwaysFails((4, 4))
        loader._store.images["graphics/opaque.png"] = poison

        # WHEN a converted copy is requested, the call must still not
        # raise,
        records, sink_id = _log_records("WARNING")
        try:
            result = loader.get_converted_image("graphics/opaque.png")
        finally:
            logger.remove(sink_id)

        # THEN the raw surface is handed back uncached (a later request
        # can still succeed), and the single warning tells the truth -
        # the actual SDL error, not the "no video mode" startup line:
        assert result is poison
        assert loader._converted_image_cache.get("graphics/opaque.png") is None
        assert len(records) == 1
        assert "graphics/opaque.png" in records[0]
        assert "simulated SDL convert failure" in records[0]
        assert "no video mode" not in records[0]
