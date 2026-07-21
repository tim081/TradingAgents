from __future__ import annotations

import base64
import csv
import hashlib
import json
import math
import os
from datetime import datetime, timedelta, timezone
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from .contracts import (
    Direction,
    FreqAISignal,
    GlassnodeMetric,
    MarketObservation,
    ResearchItem,
    RiskState,
    SessionState,
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_utc(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def append_jsonl(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n")
        handle.flush()


def latest_csv_row(path: Path) -> dict[str, str]:
    if not path.exists() or path.stat().st_size == 0:
        raise FileNotFoundError(path)
    with path.open("rb") as handle:
        header = handle.readline().decode("utf-8").strip("\r\n")
        size = path.stat().st_size
        handle.seek(max(handle.tell(), size - 65_536))
        if handle.tell() > len(header.encode("utf-8")) + 2:
            handle.readline()
        lines = handle.read().decode("utf-8").splitlines()
    rows = list(csv.DictReader([header, *lines]))
    if not rows:
        raise ValueError(f"{path}: no data rows")
    return rows[-1]


def session_state(asof: datetime) -> SessionState:
    current = parse_utc(asof)

    def active(zone: str, start_minute: int, end_minute: int) -> tuple[bool, float]:
        local = current.astimezone(ZoneInfo(zone))
        minute = local.hour * 60 + local.minute
        is_active = start_minute <= minute < end_minute
        distance = min(
            abs(minute - start_minute),
            abs(minute - end_minute),
            abs(minute + 1440 - start_minute),
            abs(minute - (end_minute + 1440)),
        )
        transition = max(0.0, 1.0 - distance / 30.0) if distance <= 30 else 0.0
        return is_active, transition

    asia, asia_transition = active("Asia/Tokyo", 9 * 60, 15 * 60)
    europe, europe_transition = active("Europe/London", 8 * 60, 16 * 60 + 30)
    us, us_transition = active("America/New_York", 9 * 60 + 30, 16 * 60)
    count = sum((asia, europe, us))
    return SessionState(
        asia_active=asia,
        europe_active=europe,
        us_active=us,
        overlap_count=count,
        transition_risk=max(asia_transition, europe_transition, us_transition),
    )


class BinanceLocalAdapter:
    def __init__(self, workspace: Path):
        configured = os.getenv("SHADOW_BINANCE_DATA_DIR", "")
        self.external = (
            Path(configured) if configured else workspace / "user_data" / "data" / "external"
        )

    def snapshot(self, symbol: str, asof: datetime) -> MarketObservation:
        current = parse_utc(asof)
        orderbook = latest_csv_row(self.external / f"orderbook_{symbol}.csv")
        funding = latest_csv_row(self.external / f"funding_{symbol}.csv")
        orderbook_time = parse_utc(orderbook["timestamp_utc"])
        funding_time = parse_utc(funding["timestamp_utc"])
        if orderbook_time > current + timedelta(seconds=5):
            raise ValueError(f"{symbol}: future-dated orderbook row")
        if funding_time > current + timedelta(seconds=5):
            raise ValueError(f"{symbol}: future-dated funding row")
        orderbook_age = max(0.0, (current - orderbook_time).total_seconds())
        funding_age = max(0.0, (current - funding_time).total_seconds())

        def finite(row: dict[str, str], key: str, default: float | None = None):
            raw = row.get(key, "")
            if raw in (None, "") and default is not None:
                return default
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError(f"{symbol}: non-finite {key}")
            return value

        open_interest = finite(funding, "open_interest", 0.0)
        return MarketObservation(
            symbol=symbol,
            observed_at_utc=orderbook_time,
            age_seconds=orderbook_age,
            mid_price=finite(orderbook, "mid_price"),
            spread_bps=finite(orderbook, "spread_bps"),
            imbalance_10bps=finite(orderbook, "imbalance_10bps"),
            funding_rate=finite(funding, "funding_rate"),
            open_interest=open_interest if open_interest > 0 else None,
            orderbook_stale=orderbook_age > 120.0,
            funding_stale=funding_age > 900.0,
        )


class StaticResearchCatalog:
    def __init__(self):
        self.package = "tradingagents.crypto_shadow.research_catalog"

    def available(self, asof: datetime, asset: str = "BTC") -> list[ResearchItem]:
        current = parse_utc(asof)
        items: list[ResearchItem] = []
        root = resources.files(self.package)
        for resource in root.iterdir():
            if resource.name.endswith(".json"):
                item = ResearchItem.model_validate_json(resource.read_text(encoding="utf-8"))
                if item.asset.upper() == asset.upper() and item.available_at_utc <= current:
                    items.append(item)
        return sorted(items, key=lambda item: item.available_at_utc)


class GlassnodeClient:
    DEFAULT_METRICS = (
        "/indicators/sopr_adjusted",
        "/market/mvrv",
        "/market/mvrv_less_155",
        "/addresses/active_count",
        "/supply/active_more_1y_percent",
    )

    def __init__(self, output_dir: Path, api_key: str | None = None):
        self.output_dir = output_dir
        self.api_key = api_key or os.getenv("GLASSNODE_API_KEY", "")

    @property
    def enabled(self) -> bool:
        return (
            bool(self.api_key) and os.getenv("SHADOW_GLASSNODE_ENABLED", "false").lower() == "true"
        )

    def fetch(self, asof: datetime) -> list[GlassnodeMetric]:
        if not self.enabled:
            return self.load_recorded(asof)
        current = parse_utc(asof)
        since = int((current - timedelta(days=14)).timestamp())
        until = int(current.timestamp())
        observations: list[GlassnodeMetric] = []
        for metric in self.DEFAULT_METRICS:
            query = urlencode({"a": "BTC", "s": since, "u": until, "i": "24h", "f": "json"})
            request = Request(
                f"https://api.glassnode.com/v1/metrics{metric}?{query}",
                headers={"X-Api-Key": self.api_key, "User-Agent": "crypto-shadow/1.0"},
            )
            try:
                with urlopen(request, timeout=20) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
                continue
            valid = [row for row in payload if int(row.get("t", 0)) <= until]
            if not valid:
                continue
            latest = valid[-1]
            value = latest.get("v")
            if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                continue
            observation = GlassnodeMetric(
                metric=metric,
                metric_time_utc=datetime.fromtimestamp(int(latest["t"]), timezone.utc),
                available_at_utc=current,
                value=float(value),
                retrieval_gated=True,
                point_in_time=False,
            )
            append_jsonl(
                self.output_dir / "glassnode_observations.jsonl",
                observation.model_dump(mode="json"),
            )
            observations.append(observation)
        return observations or self.load_recorded(current)

    def load_recorded(self, asof: datetime) -> list[GlassnodeMetric]:
        path = self.output_dir / "glassnode_observations.jsonl"
        if not path.exists():
            return []
        current = parse_utc(asof)
        latest: dict[str, GlassnodeMetric] = {}
        for raw in path.read_text(encoding="utf-8").splitlines():
            try:
                item = GlassnodeMetric.model_validate_json(raw)
            except (ValueError, json.JSONDecodeError):
                continue
            if item.available_at_utc <= current:
                latest[item.metric] = item
        return list(latest.values())


def load_freqai_signal(path: Path, symbol: str, asof: datetime) -> FreqAISignal:
    current = parse_utc(asof)
    if not path.exists():
        return FreqAISignal(symbol=symbol, asof_utc=current)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        signal = FreqAISignal.model_validate(payload)
    except (OSError, ValueError, json.JSONDecodeError):
        return FreqAISignal(symbol=symbol, asof_utc=current, source="invalid")
    age = (current - signal.asof_utc).total_seconds()
    if signal.symbol != symbol or age < 0 or age > 600:
        return FreqAISignal(symbol=symbol, asof_utc=current, source="stale")
    return signal


def freqtrade_pair(symbol: str) -> str:
    normalized = symbol.upper().replace("/", "").replace(":", "")
    if normalized.endswith("USDTUSDT"):
        normalized = normalized[:-4]
    if not normalized.endswith("USDT"):
        raise ValueError(f"unsupported perpetual symbol: {symbol}")
    return f"{normalized[:-4]}/USDT:USDT"


def _api_timestamp(value: Any) -> datetime:
    if isinstance(value, (int, float)):
        epoch = float(value)
        if epoch > 10_000_000_000:
            epoch /= 1000.0
        return datetime.fromtimestamp(epoch, timezone.utc)
    return parse_utc(str(value))


class FreqtradeSignalAdapter:
    """Read the latest analyzed FreqAI candle from the dry-run REST API."""

    def __init__(self):
        self.api_url = os.getenv("SHADOW_FREQTRADE_API_URL", "").rstrip("/")
        self.username = os.getenv("SHADOW_FREQTRADE_API_USER", "freqtrade")
        self.password = os.getenv("SHADOW_FREQTRADE_API_PASSWORD", "")
        self.timeframe = os.getenv("SHADOW_FREQTRADE_TIMEFRAME", "5m")
        self.minimum_z = max(0.0, float(os.getenv("SHADOW_FREQAI_MIN_Z", "0.75")))
        self._token = ""
        self._retry_after: datetime | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.api_url and self.password)

    def _authenticate(self) -> str:
        basic = base64.b64encode(f"{self.username}:{self.password}".encode()).decode("ascii")
        request = Request(
            f"{self.api_url}/token/login",
            data=b"",
            headers={"Authorization": f"Basic {basic}"},
            method="POST",
        )
        with urlopen(request, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return str(payload["access_token"])

    def _get(self, path: str, query: dict[str, Any]) -> Any:
        if not self._token:
            self._token = self._authenticate()
        request = Request(
            f"{self.api_url}{path}?{urlencode(query)}",
            headers={"Authorization": f"Bearer {self._token}"},
        )
        with urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    @staticmethod
    def _latest(payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("pair_candles response is not an object")
        values = payload.get("data")
        if not isinstance(values, list) or not values:
            raise ValueError("pair_candles response has no rows")
        if isinstance(values[-1], dict):
            return values[-1]
        columns = payload.get("columns")
        if not isinstance(columns, list) or len(columns) != len(values[-1]):
            raise ValueError("pair_candles columns do not match row")
        return dict(zip(columns, values[-1], strict=True))

    def signal(self, symbol: str, asof: datetime) -> FreqAISignal:
        current = parse_utc(asof)
        if not self.enabled:
            return FreqAISignal(symbol=symbol, asof_utc=current, source="freqtrade_api_disabled")
        if self._retry_after is not None and current < self._retry_after:
            return FreqAISignal(
                symbol=symbol,
                asof_utc=current,
                source="freqtrade_api_error:CircuitOpen",
            )
        try:
            payload = self._get(
                "/pair_candles",
                {
                    "pair": freqtrade_pair(symbol),
                    "timeframe": self.timeframe,
                    "limit": 5,
                },
            )
            row = self._latest(payload)
            observed = _api_timestamp(row["date"])
            age = (current - observed).total_seconds()
            if age < 0 or age > 600:
                return FreqAISignal(
                    symbol=symbol,
                    asof_utc=current,
                    source="freqtrade_api_stale",
                )
            prediction = float(row.get("&-forward_return", 0.0))
            mean = float(row.get("&-forward_return_mean", 0.0))
            std = abs(float(row.get("&-forward_return_std", 0.0)))
            z_score = (prediction - mean) / std if std > 0.0 else 0.0
            if not math.isfinite(z_score):
                z_score = 0.0
            do_predict = 1 if float(row.get("do_predict", 0.0)) == 1.0 else 0
            self._retry_after = None
            if do_predict != 1 or abs(z_score) < self.minimum_z:
                direction = Direction.FLAT
            else:
                direction = Direction.LONG if z_score > 0 else Direction.SHORT
            return FreqAISignal(
                symbol=symbol,
                asof_utc=observed,
                direction=direction,
                prediction_z=max(-10.0, min(10.0, z_score)),
                do_predict=do_predict,
                out_of_distribution=do_predict != 1,
                source=f"freqtrade_api:{freqtrade_pair(symbol)}",
            )
        except (
            HTTPError,
            URLError,
            TimeoutError,
            KeyError,
            TypeError,
            ValueError,
            json.JSONDecodeError,
        ) as error:
            self._token = ""
            self._retry_after = current + timedelta(seconds=15)
            return FreqAISignal(
                symbol=symbol,
                asof_utc=current,
                source=f"freqtrade_api_error:{type(error).__name__}",
            )


def scheduled_macro_blackout(path: Path, asof: datetime) -> bool:
    if not path.exists():
        return False
    current = parse_utc(asof)
    try:
        with path.open("r", newline="", encoding="utf-8") as handle:
            rows = csv.DictReader(handle)
            for row in rows:
                event_time = parse_utc(row["event_time_utc"])
                risk_weight = float(row.get("risk_weight", 0.0))
                if risk_weight >= 0.8 and -timedelta(
                    minutes=15
                ) <= current - event_time <= timedelta(minutes=30):
                    return True
    except (OSError, KeyError, TypeError, ValueError):
        return True
    return False


def load_risk_state(
    path: Path,
    baseline_leverage_cap: float,
    *,
    asof: datetime | None = None,
    macro_path: Path | None = None,
) -> RiskState:
    macro_block = bool(
        asof is not None and macro_path is not None and scheduled_macro_blackout(macro_path, asof)
    )
    if not path.exists():
        return RiskState(
            baseline_leverage_cap=baseline_leverage_cap,
            macro_entry_block=macro_block,
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        updated = parse_utc(payload["updated_at_utc"])
        fresh = abs((utcnow() - updated).total_seconds()) <= 120.0
        return RiskState(
            kill_switch_latched=bool(
                payload.get("kill_switch_latched", payload.get("kill_switch", False))
            ),
            macro_entry_block=macro_block,
            baseline_leverage_cap=baseline_leverage_cap,
            source_fresh=fresh,
        )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return RiskState(
            baseline_leverage_cap=baseline_leverage_cap,
            macro_entry_block=macro_block,
        )


def snapshot_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
