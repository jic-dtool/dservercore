"""Identity of the creator of a dataset: a claim in the administrative
metadata of the dataset, confirmed by a token that an identity provider or
this server signed."""

import json
import os
import shutil
import tempfile
import time
from urllib.parse import quote

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import dservercore
from dservercore import ExtensionABC, IdentityProviderABC, ValidationError

ORCID = "https://orcid.org"
SERVER = "https://dserver.example.org"
GRUMPY_ID = ORCID + "/0000-0002-1825-0097"
SLEEPY_ID = ORCID + "/0000-0001-5109-3700"


class FakeIdentityProvider(IdentityProviderABC):
    """Knows the ORCID iDs of grumpy and sleepy; signs like ORCID and like
    a server."""

    identities = {"grumpy": GRUMPY_ID, "sleepy": SLEEPY_ID}

    def __init__(self):
        self.provider_key = rsa.generate_private_key(65537, 2048)
        self.server_key = rsa.generate_private_key(65537, 2048)
        self.provider_signs_confirmations = False

    def identity_of(self, jwt_claims):
        identifier = self.identities.get(jwt_claims.get("sub"))
        if identifier is None:
            return None
        return {"scheme": "orcid", "id": identifier}

    def confirmation_issuers(self):
        return [ORCID, SERVER]

    def verify_confirmation(self, token, nonce, expected_id):
        issuer = jwt.decode(token, options={"verify_signature": False})["iss"]
        key = {ORCID: self.provider_key, SERVER: self.server_key}[issuer]
        try:
            claims = jwt.decode(
                token, key.public_key(), algorithms=["RS256"],
                options={"verify_exp": False, "verify_aud": False})
        except jwt.PyJWTError as e:
            raise ValidationError(str(e))
        if claims.get("nonce") != nonce:
            raise ValidationError("nonce does not match")
        if expected_id not in (claims["sub"], issuer + "/" + claims["sub"]):
            raise ValidationError("issued for someone else")
        return claims

    def sign_confirmation(self, identity, nonce):
        return jwt.encode(
            {"iss": SERVER, "sub": identity["id"], "nonce": nonce,
             "iat": int(time.time())},
            self.server_key, algorithm="RS256")

    def provider_token(self, sub, nonce, key=None):
        """A token as the identity provider signs it at login."""
        return jwt.encode(
            {"iss": ORCID, "sub": sub, "nonce": nonce, "aud": "APP-1",
             "iat": 1765486400, "exp": 1765486401},
            key or self.provider_key, algorithm="RS256")

    def signing_keys(self):
        return [{"kty": "RSA", "kid": "server", "iss": SERVER},
                {"kty": "RSA", "kid": "orcid", "iss": ORCID}]

    def confirmation_url(self, uri, return_url=None):
        if not self.provider_signs_confirmations:
            return None
        return SERVER + "/auth/confirm?uri=" + quote(uri, safe="")


@pytest.fixture
def provider(tmp_app_with_users):
    provider = FakeIdentityProvider()
    tmp_app_with_users.identity_providers = [provider]
    return provider


@pytest.fixture
def base_uri(tmp_app_with_users, request):
    """A base URI on disk that grumpy may register in and sleepy search."""
    import dtoolcore.utils
    from dservercore.utils import register_base_uri, register_permissions

    d = tempfile.mkdtemp()
    request.addfinalizer(lambda: shutil.rmtree(d))
    base_uri = dtoolcore.utils.sanitise_uri(d)
    register_base_uri(base_uri)
    register_permissions(base_uri, {
        "users_with_search_permissions": ["grumpy", "sleepy"],
        "users_with_register_permissions": ["grumpy"],
    })
    return base_uri


def create_dataset(base_uri, name="creator-test"):
    import dtoolcore

    proto_dataset = dtoolcore.generate_proto_dataset(
        admin_metadata=dtoolcore.generate_admin_metadata(name, "fr_lp1029"),
        base_uri=base_uri,
    )
    proto_dataset.create()
    fd, path = tempfile.mkstemp()
    os.write(fd, b"content")
    os.close(fd)
    proto_dataset.put_item(path, "item.txt")
    os.remove(path)
    proto_dataset.put_readme("---\ndescription: creator test")
    proto_dataset.freeze()
    return dtoolcore.DataSet.from_uri(proto_dataset.uri)


def headers(token):
    return {"Authorization": f"Bearer {token}",
            "Content-Type": "application/json"}


def register(client, token, dataset, base_uri):
    """Register the dataset as it is in storage, as a client does."""
    from dservercore.utils import generate_dataset_info

    dataset = type(dataset).from_uri(dataset.uri)
    info = generate_dataset_info(dataset, base_uri)
    info["frozen_at"] = str(info["frozen_at"])
    info["created_at"] = str(info["created_at"])
    info.pop("dtoolcore_version", None)
    return client.put(
        f"/uris/{quote(dataset.uri, safe='')}",
        data=json.dumps(info), headers=headers(token))


@pytest.fixture
def client(tmp_app_with_users, provider):
    return tmp_app_with_users.test_client()


@pytest.fixture
def dataset(client, base_uri, grumpy_token):
    """A dataset on disk that grumpy uploaded."""
    dataset = create_dataset(base_uri)
    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)
    return dataset


def url(dataset, suffix=""):
    return f"/creators/{quote(dataset.uri, safe='')}{suffix}"


def stored(dataset):
    import dtoolcore
    return dtoolcore.DataSet.from_uri(dataset.uri).creator


def indexed(dataset):
    from dservercore.sql_models import Dataset
    return Dataset.query.filter_by(uri=dataset.uri).first()


def search_hit(client, token, dataset):
    r = client.post("/uris", data=json.dumps({}), headers=headers(token))
    hits = [d for d in r.get_json() if d["uri"] == dataset.uri]
    assert len(hits) == 1
    return hits[0]


# --- no identity -----------------------------------------------------------

def test_dataset_without_creator_identity(client, dataset, sleepy_token):
    r = client.get(url(dataset), headers=headers(sleepy_token))
    assert r.status_code == 200
    assert r.get_json() == {
        "creator_scheme": None,
        "creator_id": None,
        "creator_set_at": None,
        "creator_confirmed_at": None,
        "creator_confirmation_issuer": None,
        "creator_confirmation_token": None,
    }
    hit = search_hit(client, sleepy_token, dataset)
    assert hit["creator_username"] == "fr_lp1029"
    assert hit["creator_id"] is None
    assert "creator_confirmation_token" not in hit


# --- setting ---------------------------------------------------------------

def test_uploader_sets_creator(client, dataset, grumpy_token):
    r = client.put(
        url(dataset), headers=headers(grumpy_token),
        data=json.dumps({"scheme": "orcid", "id": GRUMPY_ID}))
    assert r.status_code == 200, r.get_data(as_text=True)
    creator = r.get_json()
    assert creator["creator_id"] == GRUMPY_ID
    assert creator["creator_scheme"] == "orcid"
    assert creator["creator_set_at"] is not None
    assert creator["creator_confirmed_at"] is None

    # The dataset in storage carries the identity ...
    assert stored(dataset)["creator_id"] == GRUMPY_ID
    assert stored(dataset)["creator_set_at"] == pytest.approx(
        creator["creator_set_at"])
    # ... and so does the index.
    assert indexed(dataset).creator_id == GRUMPY_ID
    assert indexed(dataset).uploaded_by == "grumpy"
    hit = search_hit(client, grumpy_token, dataset)
    assert hit["creator_id"] == GRUMPY_ID
    assert hit["creator_set_at"] == pytest.approx(creator["creator_set_at"])
    assert hit["creator_confirmed_at"] is None


def test_set_creator_permissions(
        client, dataset, sleepy_token, noone_token, dopey_token,
        snowwhite_token):
    body = json.dumps({"scheme": "orcid", "id": SLEEPY_ID})

    # sleepy can see the dataset, but did not upload it.
    r = client.put(url(dataset), headers=headers(sleepy_token), data=body)
    assert r.status_code == 403
    assert stored(dataset) == {}

    # Unregistered users.
    for token in (noone_token, dopey_token):
        r = client.put(url(dataset), headers=headers(token), data=body)
        assert r.status_code == 401
        r = client.get(url(dataset), headers=headers(token))
        assert r.status_code == 401

    # The administrator may.
    r = client.put(url(dataset), headers=headers(snowwhite_token), data=body)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert stored(dataset)["creator_id"] == SLEEPY_ID


def test_set_creator_of_unknown_dataset(
        client, base_uri, snowwhite_token, grumpy_token):
    uri = base_uri + "/does-not-exist"
    r = client.put(
        f"/creators/{quote(uri, safe='')}", headers=headers(snowwhite_token),
        data=json.dumps({"scheme": "orcid", "id": GRUMPY_ID}))
    assert r.status_code == 404
    r = client.get(
        f"/creators/{quote(uri, safe='')}", headers=headers(grumpy_token))
    assert r.status_code == 404


def test_set_creator_rejects_empty_identity(client, dataset, grumpy_token):
    r = client.put(
        url(dataset), headers=headers(grumpy_token),
        data=json.dumps({"scheme": "orcid", "id": "  "}))
    assert r.status_code == 400
    r = client.put(
        url(dataset), headers=headers(grumpy_token),
        data=json.dumps({"scheme": "orcid"}))
    assert r.status_code == 422
    assert stored(dataset) == {}


# --- confirming with the signature of the server ---------------------------

def _set(client, token, dataset, identifier):
    r = client.put(
        url(dataset), headers=headers(token),
        data=json.dumps({"scheme": "orcid", "id": identifier}))
    assert r.status_code == 200, r.get_data(as_text=True)


def test_server_confirms_login(client, dataset, provider, grumpy_token):
    _set(client, grumpy_token, dataset, GRUMPY_ID)

    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({}))
    assert r.status_code == 200, r.get_data(as_text=True)
    creator = r.get_json()
    assert creator["creator_confirmation_issuer"] == SERVER
    assert creator["creator_confirmed_at"] is not None
    assert creator["confirmation_url"] is None

    # The token is in the dataset, and anyone with the public key of the
    # server can check it against the dataset.
    in_storage = stored(dataset)
    assert in_storage["creator_confirmation_issuer"] == SERVER
    assert in_storage["creator_confirmation_token"] \
        == creator["creator_confirmation_token"]
    claims = jwt.decode(
        in_storage["creator_confirmation_token"],
        provider.server_key.public_key(), algorithms=["RS256"])
    import dtoolcore
    assert claims["sub"] == GRUMPY_ID
    assert claims["nonce"] == dtoolcore.DataSet.from_uri(
        dataset.uri).creator_confirmation_nonce()
    assert in_storage["creator_confirmed_at"] == claims["iat"]

    assert indexed(dataset).creator_confirmed_at is not None
    hit = search_hit(client, grumpy_token, dataset)
    assert hit["creator_confirmation_issuer"] == SERVER
    assert hit["creator_confirmed_at"] == claims["iat"]


def test_only_the_holder_of_the_identity_confirms(
        client, dataset, grumpy_token, sleepy_token, snowwhite_token):
    _set(client, grumpy_token, dataset, GRUMPY_ID)

    # sleepy holds another identity; snow-white, the administrator, none.
    for token in (sleepy_token, snowwhite_token):
        r = client.post(
            url(dataset, "/confirmation"), headers=headers(token),
            data=json.dumps({"method": "server"}))
        assert r.status_code == 403
    assert "creator_confirmation_token" not in stored(dataset)
    assert indexed(dataset).creator_confirmed_at is None


def test_anyone_holding_the_identity_confirms(
        client, dataset, grumpy_token, sleepy_token):
    """grumpy uploaded the dataset for sleepy; sleepy, who cannot even
    register datasets, confirms."""
    _set(client, grumpy_token, dataset, SLEEPY_ID)

    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({}))
    assert r.status_code == 403

    r = client.post(
        url(dataset, "/confirmation"), headers=headers(sleepy_token),
        data=json.dumps({}))
    assert r.status_code == 200, r.get_data(as_text=True)
    assert stored(dataset)["creator_confirmation_issuer"] == SERVER


def test_nothing_to_confirm(client, dataset, grumpy_token):
    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({}))
    assert r.status_code == 400
    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({"method": "magic"}))
    assert r.status_code == 400


def test_confirmed_creator_is_only_replaced_by_administrator(
        client, dataset, grumpy_token, snowwhite_token):
    _set(client, grumpy_token, dataset, GRUMPY_ID)
    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({}))
    assert r.status_code == 200

    r = client.put(
        url(dataset), headers=headers(grumpy_token),
        data=json.dumps({"scheme": "orcid", "id": SLEEPY_ID}))
    assert r.status_code == 403
    assert stored(dataset)["creator_id"] == GRUMPY_ID

    _set(client, snowwhite_token, dataset, SLEEPY_ID)
    # The confirmation was for the other identity.
    assert stored(dataset)["creator_id"] == SLEEPY_ID
    assert "creator_confirmation_token" not in stored(dataset)
    assert indexed(dataset).creator_confirmed_at is None
    assert indexed(dataset).creator_confirmation_token is None


# --- confirming with the signature of the identity provider -----------------

def test_provider_confirms_in_web_browser(
        client, dataset, provider, grumpy_token):
    from dservercore.identity import (
        creator_confirmation_nonce,
        store_creator_confirmation,
    )

    provider.provider_signs_confirmations = True
    _set(client, grumpy_token, dataset, GRUMPY_ID)

    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({}))
    assert r.status_code == 202, r.get_data(as_text=True)
    assert r.get_json()["confirmation_url"].startswith(SERVER + "/auth/")
    assert "creator_confirmation_token" not in stored(dataset)

    # The user logs in at the identity provider, which signs the nonce of
    # the dataset; the extension hands the token to the core.
    nonce = creator_confirmation_nonce(dataset.uri)
    import dtoolcore
    assert nonce == dtoolcore.DataSet.from_uri(
        dataset.uri).creator_confirmation_nonce()
    token = provider.provider_token("0000-0002-1825-0097", nonce)
    creator = store_creator_confirmation(dataset.uri, ORCID, token)

    assert creator["creator_confirmation_issuer"] == ORCID
    assert creator["creator_confirmed_at"] == 1765486400
    assert stored(dataset)["creator_confirmation_token"] == token
    r = client.get(url(dataset), headers=headers(grumpy_token))
    assert r.get_json()["creator_confirmation_token"] == token

    # The user may still ask the server to sign instead.
    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({"method": "server"}))
    assert r.status_code == 200
    assert stored(dataset)["creator_confirmation_issuer"] == SERVER


def test_provider_method_needs_a_signing_provider(
        client, dataset, grumpy_token):
    _set(client, grumpy_token, dataset, GRUMPY_ID)
    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({"method": "provider"}))
    assert r.status_code == 400


def test_tokens_that_do_not_confirm(client, dataset, provider, grumpy_token):
    from dservercore.identity import (
        creator_confirmation_nonce,
        store_creator_confirmation,
    )

    _set(client, grumpy_token, dataset, GRUMPY_ID)
    nonce = creator_confirmation_nonce(dataset.uri)
    other_key = rsa.generate_private_key(65537, 2048)

    not_confirming = [
        # for another identity
        (ORCID, provider.provider_token("0000-0001-5109-3700", nonce)),
        # for another dataset
        (ORCID, provider.provider_token("0000-0002-1825-0097", "other")),
        # not signed by the identity provider
        (ORCID, provider.provider_token(
            "0000-0002-1825-0097", nonce, key=other_key)),
        # issued by someone this server does not know
        ("https://evil.example.org", provider.provider_token(
            "0000-0002-1825-0097", nonce)),
        # issued by the provider, passed off as issued by the server
        (SERVER, provider.provider_token("0000-0002-1825-0097", nonce)),
        (ORCID, "not-a-token"),
    ]
    for issuer, token in not_confirming:
        with pytest.raises(ValidationError):
            store_creator_confirmation(dataset.uri, issuer, token)
    assert "creator_confirmation_token" not in stored(dataset)
    assert indexed(dataset).creator_confirmed_at is None


# --- registration -----------------------------------------------------------

def test_registration_indexes_claim_but_not_a_forged_confirmation(
        client, base_uri, provider, grumpy_token):
    """Anyone who can write to a dataset can write a "confirmation" into
    it; the server only lists what it has verified."""
    dataset = create_dataset(base_uri, "forged")
    dataset.put_creator("orcid", SLEEPY_ID)
    forged = provider.provider_token(
        "0000-0001-5109-3700", dataset.creator_confirmation_nonce(),
        key=rsa.generate_private_key(65537, 2048))
    dataset.put_creator_confirmation(ORCID, forged, 1765486400)

    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)

    row = indexed(dataset)
    assert row.creator_id == SLEEPY_ID
    assert row.creator_set_at is not None
    assert row.creator_confirmed_at is None
    assert row.creator_confirmation_issuer is None
    assert row.creator_confirmation_token is None
    hit = search_hit(client, grumpy_token, dataset)
    assert hit["creator_id"] == SLEEPY_ID
    assert hit["creator_confirmed_at"] is None
    # The dataset itself is left as it is.
    assert stored(dataset)["creator_confirmation_token"] == forged


def test_registration_indexes_a_valid_confirmation(
        client, base_uri, provider, grumpy_token):
    """A dataset confirmed elsewhere, e.g. copied from another server,
    arrives with its confirmation."""
    dataset = create_dataset(base_uri, "confirmed-elsewhere")
    dataset.put_creator("orcid", SLEEPY_ID)
    token = provider.provider_token(
        "0000-0001-5109-3700", dataset.creator_confirmation_nonce())
    # What the dataset says about the time is not what counts.
    dataset.put_creator_confirmation(ORCID, token, 1)

    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)

    row = indexed(dataset)
    assert row.creator_id == SLEEPY_ID
    assert row.creator_confirmation_issuer == ORCID
    assert row.creator_confirmation_token == token
    hit = search_hit(client, grumpy_token, dataset)
    assert hit["creator_confirmed_at"] == 1765486400


def test_registration_without_identity_provider(
        tmp_app_with_users, base_uri, grumpy_token):
    """Without an extension that knows identities, claims are indexed and
    nothing is confirmed."""
    tmp_app_with_users.identity_providers = []
    client = tmp_app_with_users.test_client()
    dataset = create_dataset(base_uri, "no-provider")
    dataset.put_creator("orcid", GRUMPY_ID)
    dataset.put_creator_confirmation(ORCID, "a.b.c", 1765486400)

    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)
    assert indexed(dataset).creator_id == GRUMPY_ID
    assert indexed(dataset).creator_confirmed_at is None

    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({}))
    assert r.status_code == 403

    r = client.get("/identity/me", headers=headers(grumpy_token))
    assert r.get_json() == {
        "scheme": None, "id": None, "confirmation_methods": []}
    assert client.get("/identity/keys").get_json() == {"keys": []}


def test_reindexing_keeps_creator(client, dataset, grumpy_token):
    """Re-indexing (no request, no user) reads the identity from storage."""
    from dservercore.utils import generate_dataset_info, register_dataset
    import dtoolcore

    _set(client, grumpy_token, dataset, GRUMPY_ID)
    r = client.post(
        url(dataset, "/confirmation"), headers=headers(grumpy_token),
        data=json.dumps({}))
    assert r.status_code == 200

    base_uri = dataset.uri.rsplit("/", 1)[0]
    register_dataset(generate_dataset_info(
        dtoolcore.DataSet.from_uri(dataset.uri), base_uri))

    row = indexed(dataset)
    assert row.creator_id == GRUMPY_ID
    assert row.creator_confirmation_issuer == SERVER
    assert row.uploaded_by == "grumpy"


# --- the uploader as creator -------------------------------------------------

def test_uploader_becomes_confirmed_creator(
        tmp_app_with_users, client, dataset, grumpy_token):
    from dservercore.identity import claim_creator_for_uploader

    with tmp_app_with_users.test_request_context(
            headers=headers(grumpy_token)):
        from flask_jwt_extended import verify_jwt_in_request
        verify_jwt_in_request()
        creator = claim_creator_for_uploader(dataset.uri)

    assert creator["creator_id"] == GRUMPY_ID
    assert creator["creator_confirmation_issuer"] == SERVER
    assert stored(dataset)["creator_id"] == GRUMPY_ID
    assert stored(dataset)["creator_confirmation_issuer"] == SERVER


def test_uploader_does_not_replace_the_creator_of_a_dataset(
        tmp_app_with_users, client, base_uri, grumpy_token):
    """grumpy uploads a dataset that names sleepy as its creator."""
    from dservercore.identity import claim_creator_for_uploader

    dataset = create_dataset(base_uri, "of-sleepy")
    dataset.put_creator("orcid", SLEEPY_ID)
    assert register(client, grumpy_token, dataset, base_uri).status_code == 201

    with tmp_app_with_users.test_request_context(
            headers=headers(grumpy_token)):
        from flask_jwt_extended import verify_jwt_in_request
        verify_jwt_in_request()
        creator = claim_creator_for_uploader(dataset.uri)

    assert creator["creator_id"] == SLEEPY_ID
    assert creator["creator_confirmed_at"] is None
    assert "creator_confirmation_token" not in stored(dataset)


def test_uploader_without_identity_is_not_recorded(
        tmp_app_with_users, client, dataset, snowwhite_token):
    from dservercore.identity import claim_creator_for_uploader

    with tmp_app_with_users.test_request_context(
            headers=headers(snowwhite_token)):
        from flask_jwt_extended import verify_jwt_in_request
        verify_jwt_in_request()
        assert claim_creator_for_uploader(dataset.uri) is None
    assert stored(dataset) == {}

    # Outside a request there is no user at all.
    assert claim_creator_for_uploader(dataset.uri) is None


# --- identities and keys -----------------------------------------------------

def test_identity_of_the_user(client, provider, grumpy_token,
                              snowwhite_token, noone_token):
    r = client.get("/identity/me", headers=headers(grumpy_token))
    assert r.status_code == 200
    assert r.get_json() == {
        "scheme": "orcid", "id": GRUMPY_ID,
        "confirmation_methods": ["server"]}

    provider.provider_signs_confirmations = True
    r = client.get("/identity/me", headers=headers(grumpy_token))
    assert r.get_json()["confirmation_methods"] == ["provider", "server"]

    r = client.get("/identity/me", headers=headers(snowwhite_token))
    assert r.get_json() == {
        "scheme": None, "id": None, "confirmation_methods": []}

    assert client.get(
        "/identity/me", headers=headers(noone_token)).status_code == 401
    assert client.get("/identity/me").status_code == 401


def test_keys_are_public(client, provider):
    r = client.get("/identity/keys")
    assert r.status_code == 200
    assert r.get_json() == {"keys": provider.signing_keys()}


def test_identity_provider_is_an_optional_interface_of_extensions():
    class TokenGenerator(ExtensionABC, FakeIdentityProvider):
        def get_blueprint(self):
            return None

        def register_dataset(self, dataset_info):
            pass

    class Plain(ExtensionABC):
        def get_blueprint(self):
            return None

    assert isinstance(TokenGenerator(), dservercore.IdentityProviderABC)
    assert not isinstance(Plain(), dservercore.IdentityProviderABC)
