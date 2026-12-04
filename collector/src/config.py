"""全局配置（M1 最小集）。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

OUT_DIR = ROOT / "out"
DATA_DIR = ROOT / "data"
CORPUS_DIR = ROOT / "corpus"
DB_PATH = DATA_DIR / "index.sqlite"

CBDB_BASE = "https://cbdb.fas.harvard.edu/cbdbapi/person"
CBDB_INTERVAL = 0.4  # 请求间隔（秒）
CBDB_TIMEOUT = 20
CBDB_MAX_CANDIDATES = 40  # 姓名检索最多取多少候选

CANDIDATES_PER_PAGE = 9  # 每页候选数，对应单键 1-9

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) guji-collector/0.1"
