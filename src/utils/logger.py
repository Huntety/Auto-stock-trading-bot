"""프로젝트 공통 로거. 모든 모듈에서 이걸로 통일해서 씁니다."""
from __future__ import annotations

import logging
import sys
from pathlib import Path


def get_logger(name: str, log_dir: str = "logs/", level: str = "INFO") -> logging.Logger:
    """모듈별 로거를 생성합니다.

    콘솔 + 파일(logs/trading.log) 양쪽에 동시에 기록합니다.
    """
    logger = logging.getLogger(name)

    # 이미 핸들러가 붙어있으면 중복 추가하지 않음 (재호출 대비)
    if logger.handlers:
        return logger

    logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    formatter = logging.Formatter(
        "%(asctime)s | %(name)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    try:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(Path(log_dir) / "trading.log", encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        # 파일 시스템 쓰기 권한이 없는 환경(예: 일부 클라우드 함수)이면 콘솔만 사용
        pass

    return logger
