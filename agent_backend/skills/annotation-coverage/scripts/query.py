import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from skill_support import call_data_api, emit

emit(call_data_api("GET", "/api/v1/annotations/coverage"))
