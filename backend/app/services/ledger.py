"""Registro compartilhado (MongoDB `manabiblico`, coleções `ledger_*`).

O pipeline consulta o registro antes de pegar uma aula, para não refazer o que os bots
(Aimaás/Zadoque) já entregaram, e grava o status de cada etapa. Tudo é opcional e falha
aberto: sem MONGO_URL, sem pymongo ou com o banco fora do ar o pipeline segue só com o SQLite.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.app.config import settings

log = logging.getLogger(__name__)

DATABASE = "manabiblico"
LECTURES = "ledger_lectures"
DELIVERIES = "ledger_deliveries"
ORIGINAL_ROLE = "original"
RETRY_AFTER = 120.0
# Uma leitura por execução (begin_run força a releitura); o TTL só protege quem não chama begin_run.
CACHE_TTL = 900.0
TIMEOUT_MS = 5000

try:
    SAO_PAULO: Any = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:  # sem tzdata (Windows): o Brasil não tem horário de verão desde 2019
    SAO_PAULO = timezone(timedelta(hours=-3))

_client: Any = None
_down_until = 0.0
_cache: tuple[float, "Delivered"] | None = None
_prod_warned = False


@dataclass
class Delivered:
    """Arquivos do Drive que o registro já conhece. `originals` mapeia drive_file_id -> chave da entrega."""

    originals: dict[str, str] = field(default_factory=dict)
    derived: dict[str, str] = field(default_factory=dict)

    def reason(self, drive_file_id: str) -> str | None:
        if drive_file_id in self.originals:
            return f"já entregue no registro ({self.originals[drive_file_id]})"
        if drive_file_id in self.derived:
            return f"versão derivada de uma aula entregue ({self.derived[drive_file_id]}); não é aula nova"
        return None


def _looks_like_prod() -> bool:
    """O registro é só de homologação: banco ou URL com "prod" desliga o ledger."""
    return "prod" in DATABASE.lower() or "prod" in (settings.mongo_url or "").lower()


def enabled() -> bool:
    global _prod_warned
    if not settings.mongo_url:
        return False
    if _looks_like_prod():
        if not _prod_warned:
            _prod_warned = True
            # Sem imprimir a URL: ela carrega as credenciais.
            log.warning("registro compartilhado desligado: o banco ou a URL parece ser de produção")
        return False
    return True


def _database():
    """Banco ou None. Depois de uma falha espera RETRY_AFTER antes de tentar de novo."""
    global _client, _down_until
    if not enabled() or time.monotonic() < _down_until:
        return None
    try:
        if _client is None:
            from pymongo import MongoClient

            _client = MongoClient(
                settings.mongo_url,
                serverSelectionTimeoutMS=4000,
                connectTimeoutMS=TIMEOUT_MS,
                socketTimeoutMS=TIMEOUT_MS,
                appname="auto-ebd",
            )
        return _client[DATABASE]
    except Exception as exc:  # noqa: BLE001 - qualquer falha do registro não pode parar o pipeline
        _fail(exc)
        return None


def _fail(exc: Exception) -> None:
    global _down_until
    _down_until = time.monotonic() + RETRY_AFTER
    log.warning("registro compartilhado indisponível (%s); segue só com o SQLite", exc)


def reset() -> None:
    """Para os testes: esquece cliente, falha e cache."""
    global _client, _down_until, _cache, _prod_warned
    _client, _down_until, _cache, _prod_warned = None, 0.0, None, False


def begin_run() -> Delivered:
    """Início de uma execução: lê o registro uma vez (o cliente fica em cache) e o resto da execução reusa."""
    global _cache, _down_until
    _cache, _down_until = None, 0.0
    return load_delivered(force=True)


def load_delivered(*, force: bool = False) -> Delivered:
    """Lê as entregas. Fica em cache por CACHE_TTL; sem registro devolve vazio."""
    global _cache
    now = time.monotonic()
    if not force and _cache and now - _cache[0] < CACHE_TTL:
        return _cache[1]
    db = _database()
    if db is None:
        return Delivered()
    result = Delivered()
    try:
        for doc in db[DELIVERIES].find({}, {"delivery_key": 1, "drive_versions": 1, "reduzido_drive_file_id": 1}):
            key = str(doc.get("delivery_key") or doc.get("_id"))
            for version in doc.get("drive_versions") or []:
                file_id = version.get("file_id")
                if not file_id:
                    continue
                if version.get("role") == ORIGINAL_ROLE:
                    result.originals[file_id] = key
                else:
                    result.derived[file_id] = key
            if doc.get("reduzido_drive_file_id"):
                result.derived.setdefault(doc["reduzido_drive_file_id"], key)
    except Exception as exc:  # noqa: BLE001
        _fail(exc)
        return Delivered()
    _cache = (now, result)
    return result


def delivered_reason(drive_file_id: str) -> str | None:
    return load_delivered().reason(drive_file_id)


def _iso(value: datetime | None) -> str | None:
    """Horário de Brasília com offset (-03:00). Datas sem fuso do SQLite são UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(SAO_PAULO).isoformat()


def push_stage(lecture: Any) -> bool:
    """Grava o status atual da aula em ledger_lectures (upsert por drive_file_id)."""
    if not getattr(lecture, "drive_file_id", None):
        return False
    db = _database()
    if db is None:
        return False
    fields = {
        "drive_file_id": lecture.drive_file_id,
        "video_filename": lecture.video_filename,
        "lecture_date": str(lecture.lecture_date) if lecture.lecture_date else None,
        "status": lecture.status,
        "error": lecture.error or "",
        "transcribed": bool(lecture.transcribed),
        "summarized": bool(lecture.summarized),
        "uploaded": bool(lecture.uploaded),
        "compressed": bool(lecture.compressed),
        "publish_status": getattr(lecture, "publish_status", None) or "",
        "updated_at": _iso(lecture.updated_at) or _iso(datetime.now(timezone.utc)),
        "pipeline_source": "auto-ebd",
    }
    try:
        db[LECTURES].update_one({"_id": lecture.drive_file_id}, {"$set": fields}, upsert=True)
        return True
    except Exception as exc:  # noqa: BLE001
        _fail(exc)
        return False
