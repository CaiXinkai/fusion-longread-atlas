#!/usr/bin/env python3
from __future__ import annotations

from urllib.parse import urlencode

from skill_support import emit, parse_skill_arguments, call_data_api


args = parse_skill_arguments()
emit(call_data_api("GET", "/api/v1/literature-gene-pairs?" + urlencode({"limit": args.limit})))
