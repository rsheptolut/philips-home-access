"""The access log: parsing rows and asking for them.

Rows mirror a PhilipsSingapore account's shape; every value is invented.
"""
import pytest
from homeaccess import AccessRecord, HomeAccess, state
from homeaccess.exceptions import HomeAccessConnectionError, HomeAccessResponseError
from homeaccess.settings import Settings
from test_async_io import _devlist, _NotJsonResp, _Session

T = 1_800_000_000


@pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "STATE_DIR", tmp_path)


def _row(**kw):
    return {"id": "r1", "wifiSN": "AB1234567890", "time": T, "type": 1,
            "pwdType": 4, "pwdNum": 1, "pwdNickname": "Robin", "user": "",
            "createTime": (T + 2) * 1000, "updateTime": (T + 2) * 1000,
            "textTitle": "", "textContent": "Robin successfully unlocked by "
            "Fingerprint", "showTrack": False, **kw}


def test_an_unlock_says_who_how_and_when():
    r = AccessRecord.from_row(_row())
    assert (r.action, r.method, r.name, r.slot) == ("unlocked", "fingerprint", "Robin", 1)
    assert (r.time, r.recorded) == (T, T + 2), "createTime is in ms, time in s"


def test_a_lock_row_has_no_one():
    row = _row(type=2)
    for k in ("pwdType", "pwdNum", "pwdNickname"):
        del row[k]
    r = AccessRecord.from_row(row)
    assert (r.action, r.method, r.name, r.slot) == ("locked", None, None, None)


@pytest.mark.parametrize("kind, slot, method", [
    (0, 0, "password"), (0, 254, "admin_password"), (9, 100, "key"),
    (10, 102, "open_button"), (11, 106, "handle"), (77, 3, "type_77")])
def test_methods(kind, slot, method):
    r = AccessRecord.from_row(_row(pwdType=kind, pwdNum=slot,
                                   pwdNickname=f"\u7f16\u53f7{slot}"))
    assert r.method == method
    assert r.name is None, "a placeholder is not a name"


@pytest.mark.parametrize("row", [
    None, "x", {}, _row(type=3), _row(type=12), _row(type=13), _row(type=None),
    _row(time=None), _row(time="soon"), _row(id="")])
def test_other_rows_are_skipped(row):
    assert AccessRecord.from_row(row) is None


def test_a_row_without_extras_still_parses():
    r = AccessRecord.from_row({"id": "r", "time": str(T), "type": "2"})
    assert (r.time, r.recorded) == (T, T)


def _login():
    return {"code": 200, "data": {"users": [
        {"uid": "U1", "token": "opaque", "code": "PhilipsSingapore"}]}}


def _ha(*replies):
    sess = _Session([_login(), _devlist("AB1"), *replies])
    return HomeAccess(Settings(identifier="a@b.com", credential="pw"), session=sess), sess


async def test_the_request():
    ha, sess = _ha({"code": 200, "data": [_row()]})
    await ha.async_discover()
    assert await ha.async_access_log("AB1") == [_row()]
    _, url, kw = sess.calls[-1]
    assert url.endswith("/philips/record/operation/list")
    assert kw["json"] == {"wifiSN": "AB1", "page": 0}, "pages start at 0"
    assert kw["headers"]["lang"] == "en_US", "the cloud answers 400 without it"


async def test_past_the_end_is_empty():
    ha, _ = _ha({"code": 200, "msg": "Succeeded"})   # no `data` at all
    await ha.async_discover()
    assert await ha.async_access_log("AB1", 99) == []


@pytest.mark.parametrize("reply", [
    {"code": 500, "msg": "Internal Server Error", "data": None},
    {"code": 400, "msg": "Bad Request"}, {"code": 200, "data": {"odd": 1}}, {},
    _NotJsonResp("<html>404</html>")])
async def test_unsupported_replies_are_a_typed_error(reply):
    ha, _ = _ha(reply)
    await ha.async_discover()
    with pytest.raises(HomeAccessResponseError):
        await ha.async_access_log("AB1")


async def test_a_455_reauths_once_then_retries():
    ha, sess = _ha({"code": 455, "message": "token"}, _login(),
                   {"code": 200, "data": []})
    await ha.async_discover()
    ha.account._last_login_attempt = None
    assert await ha.async_access_log("AB1") == []
    assert sum("oauth/login" in c[1] for c in sess.calls) == 2


async def test_a_455_soon_after_a_login_does_not_log_in_again():
    ha, sess = _ha({"code": 455, "message": "token"})
    await ha.async_discover()
    with pytest.raises(HomeAccessConnectionError, match="rate-limited"):
        await ha.async_access_log("AB1")
    assert sum("oauth/login" in c[1] for c in sess.calls) == 1
