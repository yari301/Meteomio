"""Crea meteomio.zip con SOLO i file del progetto (niente cache, niente dati, niente .git).
Uso: python tools/build_zip.py OUT.zip"""
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDE = ["collector", "config", "site", "tests", "docs", "tools", ".github/workflows",
           "requirements.txt", "requirements-dev.txt", "README.md", ".gitignore"]
SKIP_PARTS = {"__pycache__", ".pytest_cache", ".git", "fixtures", "node_modules"}
SKIP_SUFFIX = {".pyc"}


def main(out):
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for item in INCLUDE:
            p = ROOT / item
            files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file())
            for f in files:
                rel = f.relative_to(ROOT)
                if SKIP_PARTS & set(rel.parts) or f.suffix in SKIP_SUFFIX:
                    continue
                z.write(f, rel.as_posix())
                n += 1
    print(f"{n} file in {out} ({Path(out).stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main(sys.argv[1])
