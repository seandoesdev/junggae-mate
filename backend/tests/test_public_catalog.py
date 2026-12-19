from urllib.parse import parse_qs

import httpx
import pytest

from app import public_catalog


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_missing_key_is_explicit():
    with pytest.raises(public_catalog.PublicDataError, match="DATA_GO_KR_SERVICE_KEY"):
        public_catalog.fetch_dataset(
            "15126468", {"LAWD_CD": "11440", "DEAL_YMD": "202609"}, service_key=""
        )


def test_planned_dataset_is_not_called():
    with pytest.raises(public_catalog.PublicDataError, match="아직 직접 호출이 활성화되지 않았습니다"):
        public_catalog.fetch_dataset("15057358", {}, service_key="secret")


def test_xml_pagination_and_encoded_key():
    requests = []

    def handler(request: httpx.Request):
        requests.append(request)
        query = parse_qs(request.url.query.decode())
        page = int(query["pageNo"][0])
        items = (
            "<item><aptNm>A</aptNm></item><item><aptNm>B</aptNm></item>"
            if page == 1
            else "<item><aptNm>C</aptNm></item>"
        )
        return httpx.Response(
            200,
            text=f"<response><header><resultCode>00</resultCode></header>"
            f"<body><items>{items}</items><totalCount>3</totalCount></body></response>",
        )

    with client_for(handler) as client:
        rows = public_catalog.fetch_dataset(
            "15126468",
            {"LAWD_CD": "11440", "DEAL_YMD": "202609"},
            service_key="abc%2B%2F%3D",
            page_size=2,
            client=client,
        )
    assert [row["aptNm"] for row in rows] == ["A", "B", "C"]
    assert len(requests) == 2
    assert parse_qs(requests[0].url.query.decode())["serviceKey"] == ["abc+/="]


def test_xml_gateway_error_is_preserved():
    def handler(_request: httpx.Request):
        return httpx.Response(
            401,
            text="<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE KEY IS NOT REGISTERED ERROR.</errMsg>"
            "<returnAuthMsg>등록되지 않은 서비스키</returnAuthMsg></cmmMsgHeader></OpenAPI_ServiceResponse>",
        )

    with client_for(handler) as client, pytest.raises(public_catalog.PublicDataError, match="등록되지 않은 서비스키"):
        public_catalog.fetch_dataset(
            "15126468", {"LAWD_CD": "11440", "DEAL_YMD": "202609"}, service_key="bad", client=client
        )


def test_required_parameters_are_validated_before_network():
    with pytest.raises(public_catalog.PublicDataError, match="DEAL_YMD"):
        public_catalog.fetch_dataset("15126468", {"LAWD_CD": "11440"}, service_key="secret")


def test_kapt_uses_documented_service_key_casing():
    seen = {}

    def handler(request: httpx.Request):
        seen.update(parse_qs(request.url.query.decode()))
        return httpx.Response(
            200,
            json={
                "response": {
                    "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE"},
                    "body": {
                        "items": {"item": [{"kaptCode": "A1001"}]},
                        "totalCount": 1,
                    },
                }
            },
        )

    with client_for(handler) as client:
        rows = public_catalog.fetch_dataset(
            "15058453", {"kaptCode": "A1001"}, service_key="key", client=client
        )
    assert rows == [{"kaptCode": "A1001"}]
    assert seen["ServiceKey"] == ["key"]
    assert "serviceKey" not in seen


def test_kapt_single_item_body_is_read():
    """공동주택 기본정보 V5 실제 응답은 items 없이 body.item 한 건으로 온다 (0건으로 읽던 버그)"""
    def handler(_request: httpx.Request):
        return httpx.Response(200, json={"response": {
            "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE"},
            "body": {"item": {"kaptCode": "A1002", "kaptName": "시험아파트"}}}})

    with client_for(handler) as client:
        rows = public_catalog.fetch_dataset("15058453", {"kaptCode": "A1002"}, service_key="key", client=client)
    assert rows == [{"kaptCode": "A1002", "kaptName": "시험아파트"}]


def test_subway_parses_json_response():
    def handler(_request: httpx.Request):
        return httpx.Response(
            200,
            json={
                "response": {
                    "header": {"resultCode": "00", "resultMsg": "NORMAL SERVICE."},
                    "body": {
                        "items": {
                            "item": [
                                {
                                    "subwayStationId": "MTR123",
                                    "subwayStationName": "공덕",
                                    "subwayRouteName": "5호선",
                                }
                            ]
                        },
                        "totalCount": 1,
                    },
                }
            },
        )

    with client_for(handler) as client:
        rows = public_catalog.fetch_dataset(
            "15098554", {"subwayStationName": "공덕"}, service_key="key", client=client
        )
    assert rows == [
        {"subwayStationId": "MTR123", "subwayStationName": "공덕", "subwayRouteName": "5호선"}
    ]


_OK = ("<response><header><resultCode>00</resultCode></header>"
       "<body><items><item><aptNm>A</aptNm></item></items><totalCount>1</totalCount></body></response>")
_TIMEOUT = ("<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICETIMEOUT_ERROR</errMsg>"
            "<returnAuthMsg>서비스 연결실패 에러</returnAuthMsg></cmmMsgHeader></OpenAPI_ServiceResponse>")


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(public_catalog.time, "sleep", lambda _s: None)


def test_transient_portal_errors_are_retried(no_sleep):
    replies = iter([httpx.Response(200, text=_TIMEOUT), httpx.Response(200, text=""), httpx.Response(200, text=_OK)])
    calls = []

    def handler(_request):
        calls.append(1)
        return next(replies)

    with client_for(handler) as client:
        rows = public_catalog.fetch_dataset("15126468", {"LAWD_CD": "11440", "DEAL_YMD": "202609"},
                                            service_key="k", client=client)
    assert [r["aptNm"] for r in rows] == ["A"] and len(calls) == 3


def test_transient_errors_give_up_after_limit_and_key_errors_are_not_retried(no_sleep, caplog):
    calls = []

    def flaky(request):
        calls.append(1)
        raise httpx.ConnectError("boom", request=request)

    with client_for(flaky) as client, pytest.raises(public_catalog.PublicDataUnavailable):
        public_catalog.fetch_dataset("15126468", {"LAWD_CD": "11440", "DEAL_YMD": "202609"},
                                     service_key="secret-key-value", client=client)
    assert len(calls) == public_catalog.RETRY_ATTEMPTS
    assert "secret-key-value" not in caplog.text

    calls.clear()

    def bad_key(_request):
        calls.append(1)
        return httpx.Response(200, text="<OpenAPI_ServiceResponse><cmmMsgHeader><errMsg>SERVICE KEY IS NOT REGISTERED ERROR."
                                        "</errMsg></cmmMsgHeader></OpenAPI_ServiceResponse>")

    with client_for(bad_key) as client, pytest.raises(public_catalog.PublicDataError, match="SERVICE KEY"):
        public_catalog.fetch_dataset("15126468", {"LAWD_CD": "11440", "DEAL_YMD": "202609"}, service_key="k", client=client)
    assert len(calls) == 1


def test_pagination_follows_rows_actually_returned_when_portal_caps_page_size():
    """건축물대장처럼 numOfRows를 무시하고 페이지당 상한(여기선 2건)으로 주는 서비스도 끝까지 모은다"""
    names = ["A", "B", "C", "D", "E"]

    def handler(request):
        q = parse_qs(request.url.query.decode())
        page = int(q["pageNo"][0])
        chunk = names[(page - 1) * 2: page * 2]
        items = "".join(f"<item><aptNm>{n}</aptNm></item>" for n in chunk)
        return httpx.Response(200, text=f"<response><header><resultCode>00</resultCode></header>"
                                        f"<body><items>{items}</items><totalCount>5</totalCount></body></response>")

    with client_for(handler) as client:
        rows = public_catalog.fetch_dataset("15126468", {"LAWD_CD": "11440", "DEAL_YMD": "202609"},
                                            service_key="k", page_size=10, client=client)
    assert [r["aptNm"] for r in rows] == names
