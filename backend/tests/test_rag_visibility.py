from datetime import date
from types import SimpleNamespace

from app import assistant, rag


def test_public_digest_request():
    assert assistant._recent_types("최신 부동산 뉴스 보여줘") == ["news"]
    assert assistant._recent_types("최근 정책과 법령 요약해줘") == ["policy", "law"]
    assert not assistant._recent_types("최근 전세사기 정책은 뭐야?")
    assert not assistant._recent_types("우리 사무소 최근 자료")


def test_digest_cites_public_only(monkeypatch):
    def recent(conn, kinds, as_of):
        assert kinds == ["news"]
        return [dict(id=119, document_id=41, location="본문", text="주택 공급 계획을 발표했습니다.",
                     title="주택 공급", publisher="정책브리핑", source_type="news", published_at=date(2026, 1, 1),
                     effective_date=None, region=None, url="https://www.korea.kr/", facts={}, score=None)]
    monkeypatch.setattr(rag, "recent_public", recent)
    user = SimpleNamespace(tenant_id=1, tenant_name="테스트")
    result = assistant.answer(None, user, "최근 뉴스와 정책", settings={"source_types": ["news"]})
    assert result["sources"][0]["id"] == "c119"
    assert result["sources"][0]["state"] == "warning"
    assert "제외" in result["opinion"] and "[c119]" in result["opinion"]
