"""CI-only, pinned bootstrap integration; no local compiler installation."""

from importlib import metadata
import os
from pathlib import Path


def apply_cache_guard():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Compiler patch is restricted to GitHub Actions")
    if metadata.version("Nuitka") != "4.4.4":
        raise RuntimeError("Review runtime cache guard before changing Nuitka version")
    source = Path(metadata.distribution("Nuitka").locate_file("nuitka/build/static_src/OnefileBootstrap.c"))
    text = source.read_text()
    if "vie_prepare_runtime_cache(payload_path" in text:
        return
    declaration = "#ifdef _NUITKA_WINMAIN_ENTRY_POINT\n"
    prepare = "    bool bool_res = expandTemplatePathFilename(payload_path, pattern, sizeof(payload_path) / sizeof(filename_char_t));\n"
    finish = '    setEnvironmentVariable("NUITKA_ONEFILE_DIRECTORY", stripBaseFilename(binary_filename));'
    if text.count(declaration) != 1 or text.count(prepare) != 1 or text.count(finish) != 1:
        raise RuntimeError("Pinned bootstrap anchors changed; refusing an unreviewed compiler patch")
    guard = (Path(__file__).parent / "runtime_cache_guard.h").read_text()
    condition = "#if !defined(_WIN32) && _NUITKA_ONEFILE_TEMP_BOOL == 0\n"
    text = text.replace(declaration, condition + guard + "\n#endif\n\n" + declaration)
    text = text.replace(prepare, prepare + condition + "    vie_prepare_runtime_cache(payload_path, sizeof(payload_path));\n    bool_res = true;\n#endif\n")
    text = text.replace(finish, condition + "    vie_finish_runtime_extraction();\n#endif\n" + finish)
    source.write_text(text)


if __name__ == "__main__":
    apply_cache_guard()
