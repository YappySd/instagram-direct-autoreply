import json

import httpx
import pytest

from direct_bot.graph import GraphError, InstagramClient, split_text
from direct_bot.mocks import FakeInstagram


def test_split_text_by_bytes():
    text = ("Довгий текст українською. " * 80).strip()
    parts = split_text(text)
    assert len(parts) > 1
    assert all(len(p.encode()) <= 1000 for p in parts)
    assert " ".join(parts).split() == text.split()


async def test_send_body_and_quick_reply_limits():
    ig = FakeInstagram()
    client = InstagramClient("tok", "123", http=httpx.AsyncClient(transport=ig.transport()))
    ids = await client.send("u1", "Оберіть", [("Дуже довга назва кнопки тут", "P1")])
    sent = ig.sent[0]
    assert ids == [sent["message_id"]]
    assert sent["recipient"] == {"id": "u1"}
    qr = sent["message"]["quick_replies"][0]
    assert qr == {"content_type": "text", "title": "Дуже довга назва кно", "payload": "P1"}
    with pytest.raises(ValueError):
        await client.send("u1", "x", [(str(i), str(i)) for i in range(14)])


async def test_long_text_split_quick_replies_on_last_part():
    ig = FakeInstagram()
    client = InstagramClient("tok", http=httpx.AsyncClient(transport=ig.transport()))
    ids = await client.send("u1", "слово " * 400, [("Ок", "OK")])
    assert len(ids) == len(ig.sent) > 1
    assert "quick_replies" not in ig.sent[0]["message"]
    assert "quick_replies" in ig.sent[-1]["message"]


async def test_human_agent_tag():
    ig = FakeInstagram()
    client = InstagramClient("tok", http=httpx.AsyncClient(transport=ig.transport()))
    await client.send("u1", "Відповідь менеджера", tag="HUMAN_AGENT")
    assert ig.sent[0]["messaging_type"] == "MESSAGE_TAG"
    assert ig.sent[0]["tag"] == "HUMAN_AGENT"


async def test_retry_on_server_error(monkeypatch):
    monkeypatch.setattr("asyncio.sleep", _no_sleep)
    ig = FakeInstagram(fail_times=2)
    client = InstagramClient("tok", http=httpx.AsyncClient(transport=ig.transport()))
    assert await client.send("u1", "привіт")
    assert len(ig.sent) == 1


async def test_error_is_parsed():
    def handler(request):
        return httpx.Response(
            400, json={"error": {"message": "outside of allowed window", "code": 10, "error_subcode": 2534022}}
        )

    client = InstagramClient("tok", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(GraphError) as err:
        await client.send("u1", "привіт")
    assert (err.value.code, err.value.subcode) == (10, 2534022)


async def test_profile_failure_is_soft():
    ig = FakeInstagram()
    client = InstagramClient("tok", http=httpx.AsyncClient(transport=ig.transport()))
    assert await client.get_profile("unknown") == {}


async def _no_sleep(_):
    return None


def test_mock_requires_token():
    ig = FakeInstagram()
    resp = ig.handler(
        httpx.Request("POST", "https://graph.instagram.com/v26.0/me/messages", content=json.dumps({}).encode())
    )
    assert resp.status_code == 401
