# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for the NetBird API client transport hardening.

Covers the security-relevant request behaviour: HTTPS enforcement warning,
refusing to follow redirects (so the auth token is not replayed to another
host), and percent-encoding of resource IDs in request paths. open_url is
mocked, so no network calls are made.

Run via:
    ansible-test units --docker default
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import http.client
import io
import socket
import ssl
import zlib
from urllib.error import HTTPError, URLError

import pytest

from ansible_collections.community.ansible_netbird.plugins.module_utils import (
    netbird_api,
)
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    NetBirdConnectionError,
    _q,
)


class FakeModule:
    """Minimal stand-in for AnsibleModule capturing warnings."""

    def __init__(self):
        self.warnings = []

    def warn(self, msg):
        self.warnings.append(msg)


class FakeResponse:
    def __init__(self, code=200, body=b'{"ok": true}'):
        self._code = code
        self._body = body

    def getcode(self):
        return self._code

    def read(self):
        return self._body


def make_api(url="https://nb.example.com"):
    return FakeModule(), None, url


class TestQuoteHelper:
    def test_encodes_path_separator(self):
        assert _q("a/b") == "a%2Fb"

    def test_encodes_query_and_fragment(self):
        assert _q("a?x=1#f") == "a%3Fx%3D1%23f"

    def test_leaves_safe_chars(self):
        assert _q("Ab-9_x.y~z") == "Ab-9_x.y~z"

    def test_coerces_non_str(self):
        assert _q(123) == "123"


class TestHttpsWarning:
    def test_http_url_warns(self):
        fm = FakeModule()
        NetBirdAPI(fm, "http://nb.example.com", "tok")
        assert any("cleartext" in w for w in fm.warnings)

    def test_https_url_is_quiet(self):
        fm = FakeModule()
        NetBirdAPI(fm, "https://nb.example.com", "tok")
        assert fm.warnings == []


class TestRequestTransport:
    def _api(self, monkeypatch, response):
        captured = {}

        def fake_open_url(url, **kwargs):
            captured["url"] = url
            captured["kwargs"] = kwargs
            return response

        monkeypatch.setattr(netbird_api, "open_url", fake_open_url)
        return NetBirdAPI(FakeModule(), "https://nb.example.com", "tok"), captured

    def test_does_not_follow_redirects(self, monkeypatch):
        api, captured = self._api(monkeypatch, FakeResponse())
        api.get("/api/groups/abc")
        assert captured["kwargs"].get("follow_redirects") == "none"

    def test_3xx_is_rejected(self, monkeypatch):
        api, _unused = self._api(monkeypatch, FakeResponse(code=302, body=b""))
        with pytest.raises(NetBirdAPIError) as exc:
            api.get("/api/groups/abc")
        assert exc.value.status_code == 302

    def test_resource_id_is_percent_encoded(self, monkeypatch):
        api, captured = self._api(monkeypatch, FakeResponse())
        api.get_group("evil/../admin?x=1#f")
        tail = captured["url"].split("/api/groups/", 1)[1]
        assert tail == "evil%2F..%2Fadmin%3Fx%3D1%23f"
        assert "/" not in tail  # no raw separator survived

    def test_nested_ids_encoded(self, monkeypatch):
        api, captured = self._api(monkeypatch, FakeResponse())
        api.get_dns_zone_record("z/1", "r/2")
        assert "z%2F1" in captured["url"]
        assert "r%2F2" in captured["url"]

    def test_normal_2xx_passes_through(self, monkeypatch):
        api, _unused = self._api(monkeypatch, FakeResponse(code=200))
        data, code = api.get("/api/groups/abc")
        assert code == 200
        assert data == {"ok": True}


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


class BrokenResponse(FakeResponse):
    """A response whose body cannot be read: the request itself was sent."""

    def __init__(self, error):
        super().__init__()
        self._error = error

    def read(self):
        raise self._error


class TestFailureAfterTheRequestWasSent:
    """A write the server may have applied must surface as a NetBirdAPIError.

    Modules catch NetBirdAPIError to report what an earlier request in the
    same task already changed. An error raised while the response is read
    is not a URLError, so it used to escape as a traceback.
    """

    @pytest.mark.parametrize('error', [
        socket.timeout('The read operation timed out'),
        ConnectionResetError(54, 'Connection reset by peer'),
        http.client.IncompleteRead(b'{"id": 1'),
        http.client.RemoteDisconnected('Remote end closed connection without response'),
        EOFError('Compressed file ended before the end-of-stream marker was reached'),
        zlib.error('Error -3 while decompressing data: invalid block type'),
        ssl.SSLEOFError(8, 'EOF occurred in violation of protocol'),
    ])
    def test_a_failed_read_is_a_connection_error(self, monkeypatch, error):
        monkeypatch.setattr(netbird_api, 'open_url', lambda *a, **kw: BrokenResponse(error))
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdConnectionError) as caught:
            api.put('/api/integrations/scim-idp/1', data={'enabled': False})
        assert isinstance(caught.value, NetBirdAPIError)
        assert caught.value.status_code == -1
        assert 'may have been applied' in str(caught.value)
        assert caught.value.maybe_applied is True

    def test_a_tls_failure_while_opening_is_still_a_tls_error(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise ssl.SSLCertVerificationError(1, 'certificate verify failed')

        monkeypatch.setattr(netbird_api, 'open_url', refuse)
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(netbird_api.NetBirdSSLError) as caught:
            api.get('/api/users')
        assert 'may have been applied' not in str(caught.value)

    def test_a_timeout_while_opening_is_a_connection_error_too(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise socket.timeout('timed out')

        monkeypatch.setattr(netbird_api, 'open_url', refuse)
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdConnectionError):
            api.get('/api/users')

    def test_a_connection_that_was_never_made_cannot_have_applied_anything(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise URLError('Connection refused')

        monkeypatch.setattr(netbird_api, 'open_url', refuse)
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdConnectionError) as caught:
            api.put('/api/integrations/scim-idp/1', data={'enabled': False})
        assert caught.value.maybe_applied is False

    def test_an_http_error_is_still_an_api_error_with_its_status(self, monkeypatch):
        def refuse(*args, **kwargs):
            raise HTTPError('https://nb.example.com/api/users', 403, 'Forbidden', {}, io.BytesIO(b'{"message": "no"}'))

        monkeypatch.setattr(netbird_api, 'open_url', refuse)
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdAPIError) as caught:
            api.get('/api/users')
        assert caught.value.status_code == 403
        assert not isinstance(caught.value, NetBirdConnectionError)


class BrokenBody(io.BytesIO):
    """The body of an HTTP error answer that cannot be read."""

    error = socket.timeout('The read operation timed out')

    def read(self, *args, **kwargs):
        raise self.error


class TruncatedBody(BrokenBody):
    error = EOFError('Compressed file ended before the end-of-stream marker was reached')


class TestErrorAnswerWhoseBodyCannotBeRead:

    @pytest.mark.parametrize('body', [BrokenBody, TruncatedBody])
    def test_the_status_is_kept_and_the_failure_is_an_api_error(self, monkeypatch, body):
        def refuse(*args, **kwargs):
            raise HTTPError('https://nb.example.com/api/x', 500, 'Internal Server Error', {}, body())

        monkeypatch.setattr(netbird_api, 'open_url', refuse)
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdAPIError) as caught:
            api.put('/api/integrations/scim-idp/1', data={'enabled': False})
        assert caught.value.status_code == 500
        assert '500' in str(caught.value)


class TestAnswerThatIsNeitherJsonNorUtf8:

    def test_a_success_body_is_returned_as_text(self, monkeypatch):
        monkeypatch.setattr(netbird_api, 'open_url', lambda *a, **kw: FakeResponse(body=b'\xff\xfe not json'))
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        data, status = api.get('/api/x')
        assert status == 200
        assert 'not json' in data


class TestTheErrorForARequestThatMayHaveBeenApplied:

    def test_the_message_and_the_flag_come_together(self):
        error = NetBirdConnectionError.after_sending('PUT', '/api/x', socket.timeout('timed out'))
        assert error.maybe_applied is True
        assert error.status_code == -1
        assert 'PUT /api/x' in str(error)
        assert 'timed out' in str(error)
        assert 'may have been applied' in str(error)


class TestATlsFailureThatOpenUrlRaisesItself:
    """urllib wraps a failure to connect or to send in URLError. A TLS error
    that reaches the client bare came while the answer was awaited."""

    @pytest.mark.parametrize('error', [
        ssl.SSLEOFError(8, 'EOF occurred in violation of protocol'),
        ssl.SSLError(1, '[SSL] record layer failure'),
        ssl.SSLZeroReturnError(6, 'TLS/SSL connection has been closed (EOF)'),
    ])
    def test_a_disconnect_may_have_applied_the_request(self, monkeypatch, error):
        def refuse(*args, **kwargs):
            raise error

        monkeypatch.setattr(netbird_api, 'open_url', refuse)
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdAPIError) as caught:
            api.post('/api/integrations/scim-idp/1/token')
        assert caught.value.maybe_applied is True
        assert caught.value.status_code == -1
        assert 'may have been applied' in str(caught.value)

    @pytest.mark.parametrize('error', [
        ssl.SSLCertVerificationError(1, 'certificate verify failed'),
        URLError(ssl.SSLCertVerificationError(1, 'certificate verify failed')),
        URLError(ssl.SSLError(1, 'wrong version number')),
    ])
    def test_a_failure_to_set_the_connection_up_cannot_have(self, monkeypatch, error):
        def refuse(*args, **kwargs):
            raise error

        monkeypatch.setattr(netbird_api, 'open_url', refuse)
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdAPIError) as caught:
            api.post('/api/integrations/scim-idp/1/token')
        assert caught.value.maybe_applied is False
        assert 'may have been applied' not in str(caught.value)

    def test_a_read_that_lost_its_answer_was_not_applied(self):
        error = NetBirdConnectionError.after_sending('GET', '/api/x', socket.timeout('timed out'))
        assert error.maybe_applied is False
        assert error.status_code == -1
        assert 'GET /api/x' in str(error)
        assert 'may have been applied' not in str(error)

    def test_a_get_whose_body_is_lost_is_a_connection_error_without_the_flag(self, monkeypatch):
        monkeypatch.setattr(netbird_api, 'open_url', lambda *a, **kw: BrokenResponse(socket.timeout('timed out')))
        api = NetBirdAPI(FakeModule(), 'https://nb.example.com', 'tok')
        with pytest.raises(NetBirdConnectionError) as caught:
            api.get('/api/integrations/scim-idp')
        assert caught.value.maybe_applied is False
        assert 'may have been applied' not in str(caught.value)
