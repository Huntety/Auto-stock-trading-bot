"""
YAML 설정 파일과 .env 환경변수를 함께 로드하는 싱글턴 클래스.

사용 예:
    from src.utils.config_loader import Config
    cfg = Config()
    cfg.get("market.target")          # "kr"
    cfg.get("model.lightgbm.n_estimators")  # 300
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import yaml
from dotenv import load_dotenv


class Config:
    """설정을 한 곳에서 관리하는 싱글턴.

    같은 프로세스 내에서 여러 번 Config()를 호출해도
    파일을 다시 읽지 않고 캐시된 값을 반환합니다.
    """

    _instance: Optional["Config"] = None
    _data: dict = {}

    def __new__(cls, config_path: str = "config/config.yaml") -> "Config":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._load(config_path)
        return cls._instance

    def _load(self, config_path: str) -> None:
        # .env 는 프로젝트 루트에서 자동 탐색
        load_dotenv()

        path = Path(config_path)
        if not path.exists():
            raise FileNotFoundError(f"설정 파일을 찾을 수 없습니다: {path}")

        with open(path, "r", encoding="utf-8") as f:
            self._data = yaml.safe_load(f)

    def get(self, dotted_key: str, default: Any = None) -> Any:
        """'market.target' 처럼 점(.)으로 중첩 키에 접근합니다."""
        keys = dotted_key.split(".")
        value: Any = self._data
        for key in keys:
            if not isinstance(value, dict) or key not in value:
                return default
            value = value[key]
        return value

    @staticmethod
    def env(key: str, default: Optional[str] = None) -> Optional[str]:
        """환경변수(.env) 값을 읽습니다. API 키 등 민감정보는 반드시 이걸로."""
        return os.getenv(key, default)

    def reload(self, config_path: str = "config/config.yaml") -> None:
        """설정을 강제로 다시 읽습니다 (테스트 등에서 유용)."""
        self._load(config_path)
