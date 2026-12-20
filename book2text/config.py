from __future__ import annotations

import copy
import types
from pathlib import Path

import yaml

DEFAULTS = {
    "text_layer": {"min_chars": 60, "good_char_ratio": 0.85},
    "ocr": {
        "enabled": True,
        "dpi": 300,
        "max_side_px": 4000,
        "use_source_res": True,
        "flag_below_score": 0.65,
    },
    "crops": {"dpi": 220, "padding": 4, "min_area_ratio": 0.008, "max_area_ratio": 0.90},
    "tables": {"native_detect": True, "save_csv": True},
    "figures": {"detect_uncaptioned": True, "edge_threshold": 0.035},
    "layout": {
        "drop_headers_footers": True,
        "band_ratio": 0.08,
        "repeat_ratio": 0.30,
        "merge_paragraphs": True,
    },
    "output": {
        "formats": ["md", "txt", "docx"],
        "docx_font": "宋体",
        "docx_size": 11,
        "docx_image_max_width_in": 5.8,
    },
}


def _merge(dst: dict, src: dict) -> None:
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = v


def _ns(value):
    if isinstance(value, dict):
        return types.SimpleNamespace(**{k: _ns(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_ns(v) for v in value]
    return value


def load(path: str | Path | None = None):
    data = copy.deepcopy(DEFAULTS)
    if path:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"配置文件不存在: {p}")
        loaded = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        _merge(data, loaded)
    return _ns(data)


def plain(cfg) -> dict:
    if isinstance(cfg, types.SimpleNamespace):
        return {k: plain(v) for k, v in vars(cfg).items()}
    if isinstance(cfg, list):
        return [plain(v) for v in cfg]
    return cfg
