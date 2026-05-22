from datetime import date, datetime, timezone
from src.briefing.schema import BriefingItem, BriefingSource, Briefing


def test_briefing_item_roundtrip():
    item = BriefingItem(
        name="vix_close", value=14.2,
        as_of=date(2026, 5, 15),
        source_url="https://example.com",
        confidence="medium",
        engine_corresponds_to="rho_t",
    )
    payload = item.to_dict()
    assert payload["name"] == "vix_close"
    assert payload["as_of"] == "2026-05-15"
    assert payload["engine_corresponds_to"] == "rho_t"


def test_briefing_assembly_manifest_sha_deterministic():
    src = BriefingSource(status="ok", items=[
        BriefingItem(name="a", value=1.0, as_of=date(2026, 5, 15),
                     source_url="u", confidence="high", engine_corresponds_to="s_t"),
    ])
    brief1 = Briefing(week_end=date(2026, 5, 15),
                      as_of_utc=datetime(2026, 5, 15, 20, 15, tzinfo=timezone.utc),
                      fetcher_version="0.1.0",
                      sources={"market_signals": src})
    brief2 = Briefing(week_end=date(2026, 5, 15),
                      as_of_utc=datetime(2026, 5, 15, 20, 15, tzinfo=timezone.utc),
                      fetcher_version="0.1.0",
                      sources={"market_signals": src})
    assert brief1.manifest_sha256() == brief2.manifest_sha256()
