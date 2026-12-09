"""Wspólne dla counters.py, commit_refs.py i task_ids.py: git, pliki, konfiguracja, sekcje generowane."""
import fnmatch, io, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(HERE, "config.yaml")
AUTO = re.compile(r"<!-- AUTO(?:-[A-Z]+)?:(START|END) -->")


def sh(*a, check=False):
    """Kodowanie jawne: samo text=True dekoduje stroną kodową systemu (cp1250 na polskim
    Windowsie) i polskie ścieżki wracają zepsute (task_ids.py, 10.09.2026)."""
    r = subprocess.run(a, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        sys.exit(f"błąd: {' '.join(a[:3])}…: {r.stderr.strip()}")
    return r


def to_root():
    os.chdir(sh("git", "rev-parse", "--show-toplevel", check=True).stdout.strip())


def read(path):
    """newline="" — pozycje i zapis na bajtach pliku, bez zamiany CRLF po drodze."""
    return io.open(path, encoding="utf-8", newline="").read()


def write(path, text):
    io.open(path, "w", encoding="utf-8", newline="").write(text)


def load_yaml(path):
    import yaml
    with io.open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def excluded(path, patterns):
    return any(fnmatch.fnmatch(path, p) for p in patterns)



def generated_lines(lines):
    """Numery linii wewnątrz sekcji AUTO — te przepisze generator, nie narzędzia syncu."""
    out, inside = set(), False
    for i, line in enumerate(lines, 1):
        for m in AUTO.finditer(line):
            inside = m.group(1) == "START"
        if inside:
            out.add(i)
    return out
