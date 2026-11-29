"""見本データを本番の data へ入れないための関門。判定はここだけ。"""
from __future__ import annotations

from pathlib import Path

import yaml

from app import config as cfg


class ProductionDataError(RuntimeError):
    """今の data_dir が本番の置き場。見本データは入れない。"""


def _declared_data_dir(path: Path) -> Path | None:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None
    value = raw.get("data_dir") if isinstance(raw, dict) else None
    return Path(str(value)).expanduser().resolve() if value else None


def production_data_dirs() -> set[Path]:
    """本番の data の置き場として扱うパス（設定の既定・本番の設定ファイルが指すもの・リポジトリの隣の data）。"""
    found: set[Path] = {
        Path(cfg.Config().data_dir).expanduser().resolve(),                    # 設定が無いときの既定
        (cfg.REPO_ROOT.parent / "data").resolve(),                              # <本番の置き場>/data（app-strata の隣）
        Path("/data1tb/ControlDeck/data").resolve(),
    }
    for conf in (cfg.REPO_ROOT / "config" / "config.yaml", Path.home() / ".config" / "control-deck" / "config.yaml"):
        declared = _declared_data_dir(conf) if conf.exists() else None
        if declared is not None:
            found.add(declared)
    return found


def is_production_data(data_dir: Path | None = None) -> bool:
    target = (data_dir or cfg.data_dir()).expanduser().resolve()
    return any(target == prod or prod in target.parents for prod in production_data_dirs())


def assert_not_production() -> Path:
    """本番の data なら止める。安全なら今の data_dir を返す。"""
    target = cfg.data_dir().resolve()
    if is_production_data(target):
        raise ProductionDataError(f"本番の data には見本データを入れません: {target}")
    return target
