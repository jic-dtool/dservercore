"""Signatures of datasets: write-once records next to a frozen dataset, in
which the holder of an identity vouches for the dataset with a token that an
identity provider or this server signed. The creator a dataset names in its
administrative metadata is a claim; signatures back it."""

import json
import os
import shutil
import tempfile
import time
from urllib.parse import quote

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import dtoolcore
import dtoolcore.signature
import dtoolcore.utils

import dservercore
from dservercore import (
    AuthorizationError,
    ExtensionABC,
    IdentityProviderABC,
    UnknownURIError,
    ValidationError,
)

ORCID = "https://orcid.org"
SERVER = "https://dserver.example.org"
GRUMPY_ID = ORCID + "/0000-0002-1825-0097"
SLEEPY_ID = ORCID + "/0000-0001-5109-3700"
SNOWWHITE_ID = ORCID + "/0000-0003-1415-9269"
SIGNED_AT = 1765486400


class FakeIdentityProvider(IdentityProviderABC):
    """Knows the ORCID iDs of the users; signs like ORCID and like a
    server."""

    def __init__(self):
        self.identities = {
            "grumpy": GRUMPY_ID,
            "sleepy": SLEEPY_ID,
            "snow-white": SNOWWHITE_ID,
        }
        self.provider_key = rsa.generate_private_key(65537, 2048)
        self.server_key = rsa.generate_private_key(65537, 2048)
        self.provider_signs = False

    def identity_of(self, jwt_claims):
        identifier = self.identities.get(jwt_claims.get("sub"))
        if identifier is None:
            return None
        return {"scheme": "orcid", "id": identifier}

    def signature_issuers(self):
        return [ORCID, SERVER]

    def verify_signature(self, token, nonce, expected_id):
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
        if not dtoolcore.signature.subject_matches(
                expected_id, issuer, claims["sub"]):
            raise ValidationError("issued for someone else")
        return claims

    def sign(self, identity, nonce):
        return jwt.encode(
            {"iss": SERVER, "sub": identity["id"], "nonce": nonce,
             "iat": int(time.time())},
            self.server_key, algorithm="RS256")

    def provider_token(self, sub, nonce, key=None, iat=SIGNED_AT):
        """A token as the identity provider signs it at login."""
        return jwt.encode(
            {"iss": ORCID, "sub": sub, "nonce": nonce, "aud": "APP-1",
             "iat": iat, "exp": iat + 1},
            key or self.provider_key, algorithm="RS256")

    def signing_keys(self):
        return [{"kty": "RSA", "kid": "server", "iss": SERVER},
                {"kty": "RSA", "kid": "orcid", "iss": ORCID}]

    def signing_url(self, uri, return_url=None):
        if not self.provider_signs:
            return None
        return SERVER + "/auth/sign?uri=" + quote(uri, safe="")


@pytest.fixture
def provider(tmp_app_with_users):
    provider = FakeIdentityProvider()
    tmp_app_with_users.identity_providers = [provider]
    return provider


def _base_uri(request):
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


@pytest.fixture
def base_uri(tmp_app_with_users, request):
    """A base URI on disk that grumpy may register in and sleepy search."""
    return _base_uri(request)


@pytest.fixture
def other_base_uri(tmp_app_with_users, request):
    return _base_uri(request)


def create_dataset(base_uri, name="signature-test", creator=None, uuid=None,
                   content=b"content"):
    admin_metadata = dtoolcore.generate_admin_metadata(name, "fr_lp1029")
    if uuid is not None:
        admin_metadata["uuid"] = uuid
    proto_dataset = dtoolcore.generate_proto_dataset(
        admin_metadata=admin_metadata,
        base_uri=base_uri,
    )
    proto_dataset.create()
    fd, path = tempfile.mkstemp()
    os.write(fd, content)
    os.close(fd)
    proto_dataset.put_item(path, "item.txt")
    os.remove(path)
    proto_dataset.put_readme("---\ndescription: signature test")
    if creator is not None:
        # The creator is named before freezing, and frozen with the dataset.
        proto_dataset.put_creator("orcid", creator)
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
    """A dataset on disk that grumpy uploaded; it names no creator."""
    dataset = create_dataset(base_uri)
    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)
    return dataset


@pytest.fixture
def dataset_of_sleepy(client, base_uri, grumpy_token):
    """A dataset on disk that grumpy uploaded and that names sleepy as its
    creator."""
    dataset = create_dataset(base_uri, "of-sleepy", creator=SLEEPY_ID)
    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)
    return dataset


def url(dataset, suffix=""):
    return f"/signatures/{quote(dataset.uri, safe='')}{suffix}"


def stored(dataset):
    """The signature records of the dataset in storage, by name."""
    dataset = dtoolcore.DataSet.from_uri(dataset.uri)
    return {name: dataset.get_signature(name)
            for name in dataset.list_signature_names()}


def admin_metadata_bytes(dataset):
    with open(dataset._storage_broker.get_admin_metadata_key(), "rb") as fh:
        return fh.read()


def indexed(dataset):
    from dservercore.sql_models import Dataset
    return Dataset.query.filter_by(uri=dataset.uri).first()


def listed(client, token, dataset):
    r = client.get(url(dataset), headers=headers(token))
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def search_hit(client, token, dataset):
    """The dataset as the search plugin returns it."""
    r = client.post("/uris", data=json.dumps({}), headers=headers(token))
    hits = [d for d in r.get_json() if d["uri"] == dataset.uri]
    assert len(hits) == 1
    return hits[0]


def list_hit(client, token, dataset):
    """The dataset as listed from the SQL table."""
    r = client.get("/uris", headers=headers(token))
    hits = [d for d in r.get_json() if d["uri"] == dataset.uri]
    assert len(hits) == 1
    return hits[0]


def statement_of(dataset, subject, **kwargs):
    return dtoolcore.DataSet.from_uri(dataset.uri).signature_statement(
        "orcid", subject, **kwargs)


def orcid_record(provider, dataset, subject=SLEEPY_ID, **kwargs):
    """A signature of the dataset as ORCID issues it for the subject."""
    statement = statement_of(dataset, subject)
    token = provider.provider_token(
        subject[len(ORCID) + 1:],
        dtoolcore.signature.statement_nonce(statement), **kwargs)
    return {"statement": statement, "issuer": ORCID, "token": token}


def request_signature(client, token, dataset, **body):
    return client.post(
        url(dataset, "/request"), headers=headers(token),
        data=json.dumps(body))


SUMMARY_KEYS = {"name", "role", "scheme", "subject", "issuer", "signed_at"}
SIGNATURE_KEYS = SUMMARY_KEYS | {"readme_changed", "statement", "token"}


# --- nothing signed --------------------------------------------------------

def test_dataset_without_creator_and_signatures(
        client, dataset, sleepy_token):
    assert listed(client, sleepy_token, dataset) == {
        "uri": dataset.uri,
        "uuid": dataset.uuid,
        "creator_scheme": None,
        "creator_id": None,
        "signatures": [],
    }
    for hit in (search_hit(client, sleepy_token, dataset),
                list_hit(client, sleepy_token, dataset)):
        assert hit["creator_username"] == "fr_lp1029"
        assert hit["creator_scheme"] is None
        assert hit["creator_id"] is None
        assert hit["signatures"] == []
    r = client.get(
        f"/uris/{quote(dataset.uri, safe='')}", headers=headers(sleepy_token))
    assert r.get_json()["signatures"] == []


def test_named_creator_is_indexed_as_a_claim(
        client, dataset_of_sleepy, sleepy_token):
    dataset = dataset_of_sleepy
    assert indexed(dataset).creator_scheme == "orcid"
    assert indexed(dataset).creator_id == SLEEPY_ID
    for found in (listed(client, sleepy_token, dataset),
                  search_hit(client, sleepy_token, dataset),
                  list_hit(client, sleepy_token, dataset)):
        assert found["creator_scheme"] == "orcid"
        assert found["creator_id"] == SLEEPY_ID
        # Naming a creator does not sign anything.
        assert found["signatures"] == []


def test_listing_signatures_needs_access(
        client, dataset, base_uri, sleepy_token, noone_token, dopey_token,
        grumpy_token):
    from dservercore.utils import register_permissions

    # Unregistered users.
    for token in (noone_token, dopey_token):
        assert client.get(
            url(dataset), headers=headers(token)).status_code == 401
        assert client.post(
            url(dataset), headers=headers(token),
            data=json.dumps({})).status_code == 401
        assert request_signature(client, token, dataset).status_code == 401
    assert client.get(url(dataset)).status_code == 401

    unknown = f"/signatures/{quote(base_uri + '/does-not-exist', safe='')}"
    assert client.get(
        unknown, headers=headers(grumpy_token)).status_code == 404

    register_permissions(base_uri, {
        "users_with_search_permissions": ["grumpy"],
        "users_with_register_permissions": ["grumpy"],
    })
    assert client.get(
        url(dataset), headers=headers(sleepy_token)).status_code == 403
    assert client.post(
        url(dataset), headers=headers(sleepy_token),
        data=json.dumps({})).status_code == 403


# --- registration ----------------------------------------------------------

def test_registration_indexes_only_verifiable_signatures(
        client, base_uri, provider, grumpy_token):
    """Anyone who can write to a dataset can write a "signature" next to
    it; the server only lists what it has verified."""
    dataset = create_dataset(base_uri, "signed-elsewhere", creator=SLEEPY_ID)
    other_key = rsa.generate_private_key(65537, 2048)

    valid = orcid_record(provider, dataset)
    # not signed by the identity provider
    forged = orcid_record(provider, dataset, key=other_key, iat=1)
    # issued by someone this server does not know
    unknown_issuer = dict(
        orcid_record(provider, dataset, iat=2),
        issuer="https://evil.example.org")
    # a token of the provider for another statement: sleepy logged in
    # somewhere, and the token is passed off as a signature of grumpy
    statement = statement_of(dataset, GRUMPY_ID)
    for_someone_else = {
        "statement": statement, "issuer": ORCID,
        "token": provider.provider_token(
            "0000-0001-5109-3700",
            dtoolcore.signature.statement_nonce(statement), iat=3)}
    # a token of the provider that does not carry the nonce of the statement
    without_nonce = {
        "statement": statement_of(dataset, SLEEPY_ID), "issuer": ORCID,
        "token": provider.provider_token(
            "0000-0001-5109-3700", "other", iat=4)}

    names = {}
    for key, record in [
            ("valid", valid), ("forged", forged),
            ("unknown_issuer", unknown_issuer),
            ("for_someone_else", for_someone_else),
            ("without_nonce", without_nonce)]:
        names[key] = dataset.put_signature(**record)
    assert len(set(names.values())) == 5

    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)

    rows = indexed(dataset).signatures
    assert [row.name for row in rows] == [names["valid"]]
    assert rows[0].subject == SLEEPY_ID
    assert rows[0].issuer == ORCID
    assert rows[0].token == valid["token"]
    assert json.loads(rows[0].statement) == valid["statement"]

    summary = {
        "name": names["valid"], "role": "creator", "scheme": "orcid",
        "subject": SLEEPY_ID, "issuer": ORCID, "signed_at": SIGNED_AT}
    assert search_hit(client, grumpy_token, dataset)["signatures"] \
        == [summary]
    assert list_hit(client, grumpy_token, dataset)["signatures"] == [summary]
    assert listed(client, grumpy_token, dataset)["signatures"] == [dict(
        summary, readme_changed=False, statement=valid["statement"],
        token=valid["token"])]

    # The dataset itself is left as it is.
    assert set(stored(dataset)) == set(names.values())


def test_registration_does_not_trust_what_a_client_says(
        client, base_uri, provider, grumpy_token):
    """The signatures a client sends along are verified like any other."""
    from dservercore.utils import generate_dataset_info

    dataset = create_dataset(base_uri, "client-says")
    record = orcid_record(
        provider, dataset, key=rsa.generate_private_key(65537, 2048))
    info = generate_dataset_info(dataset, base_uri)
    info["frozen_at"] = str(info["frozen_at"])
    info["created_at"] = str(info["created_at"])
    info.pop("dtoolcore_version", None)
    info["signatures"] = {
        dtoolcore.signature.signature_name(record["token"]): record,
        "not-a-record": {"statement": {"role": "creator"}},
    }
    r = client.put(
        f"/uris/{quote(dataset.uri, safe='')}",
        data=json.dumps(info), headers=headers(grumpy_token))
    assert r.status_code == 201, r.get_data(as_text=True)
    assert indexed(dataset).signatures == []
    assert search_hit(client, grumpy_token, dataset)["signatures"] == []

    # A valid signature stored under a name that is not that of its token
    # is not what dtoolcore writes.
    record = orcid_record(provider, dataset)
    info["signatures"] = {"some-name": record}
    r = client.put(
        f"/uris/{quote(dataset.uri, safe='')}",
        data=json.dumps(info), headers=headers(grumpy_token))
    assert r.status_code == 200, r.get_data(as_text=True)
    assert indexed(dataset).signatures == []

    # Registering without saying anything about signatures.
    del info["signatures"]
    r = client.put(
        f"/uris/{quote(dataset.uri, safe='')}",
        data=json.dumps(info), headers=headers(grumpy_token))
    assert r.status_code == 200, r.get_data(as_text=True)
    assert indexed(dataset).signatures == []


def test_copy_with_same_uuid_and_other_content_is_not_signed(
        client, base_uri, other_base_uri, provider, grumpy_token):
    """Signatures belong to a registered copy and its content: a dataset
    with the UUID of a signed one and other content does not show them."""
    genuine = create_dataset(base_uri, "genuine", creator=SLEEPY_ID)
    record = orcid_record(provider, genuine)
    name = genuine.put_signature(**record)
    assert register(
        client, grumpy_token, genuine, base_uri).status_code == 201

    tampered = create_dataset(
        other_base_uri, "genuine", creator=SLEEPY_ID, uuid=genuine.uuid,
        content=b"something else")
    # dtoolcore refuses to add the signature; write it to storage directly.
    tampered._storage_broker.put_signature(name, record)
    assert register(
        client, grumpy_token, tampered, other_base_uri).status_code == 201

    faithful = create_dataset(
        other_base_uri, "faithful", creator=SLEEPY_ID, uuid=genuine.uuid)
    faithful._storage_broker.put_signature(name, record)

    assert [s.name for s in indexed(genuine).signatures] == [name]
    assert indexed(tampered).uuid == genuine.uuid
    assert indexed(tampered).signatures == []
    assert listed(client, grumpy_token, tampered)["signatures"] == []
    assert search_hit(client, grumpy_token, tampered)["signatures"] == []
    assert set(stored(tampered)) == {name}

    # Registering the tampered copy does not touch the genuine one.
    assert [s["name"] for s in listed(
        client, grumpy_token, genuine)["signatures"]] == [name]

    r = client.get(
        f"/uuids/{genuine.uuid}", headers=headers(grumpy_token))
    assert {d["uri"]: len(d["signatures"]) for d in r.get_json()} == {
        genuine.uri: 1, tampered.uri: 0}


def test_registration_without_identity_provider(
        tmp_app_with_users, base_uri, grumpy_token):
    """Without an extension that knows identities, named creators are
    indexed and no signature is."""
    tmp_app_with_users.identity_providers = []
    client = tmp_app_with_users.test_client()
    dataset = create_dataset(base_uri, "no-provider", creator=GRUMPY_ID)
    dataset.put_signature(
        statement_of(dataset, GRUMPY_ID), ORCID, "a.b.c")

    r = register(client, grumpy_token, dataset, base_uri)
    assert r.status_code == 201, r.get_data(as_text=True)
    assert indexed(dataset).creator_id == GRUMPY_ID
    assert indexed(dataset).signatures == []

    r = request_signature(client, grumpy_token, dataset)
    assert r.status_code == 403

    r = client.get("/identity/me", headers=headers(grumpy_token))
    assert r.get_json() == {
        "scheme": None, "id": None, "signing_methods": []}
    assert client.get("/identity/keys").get_json() == {"keys": []}


def test_reindexing_keeps_signatures(client, dataset, grumpy_token):
    """Re-indexing (no request, no user) reads the signatures from
    storage."""
    from dservercore.utils import generate_dataset_info, register_dataset

    r = request_signature(client, grumpy_token, dataset)
    assert r.status_code == 200, r.get_data(as_text=True)
    name = r.get_json()["signature"]["name"]

    base_uri = dataset.uri.rsplit("/", 1)[0]
    for _ in range(2):
        register_dataset(generate_dataset_info(
            dtoolcore.DataSet.from_uri(dataset.uri), base_uri))

    row = indexed(dataset)
    assert [s.name for s in row.signatures] == [name]
    assert row.signatures[0].issuer == SERVER
    assert row.uploaded_by == "grumpy"


def test_deleting_a_dataset_removes_its_signatures_from_the_index(
        client, dataset, grumpy_token):
    from dservercore.sql_models import Signature
    from dservercore.utils import delete_dataset

    r = request_signature(client, grumpy_token, dataset)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert Signature.query.count() == 1

    delete_dataset(dataset.uri)
    assert Signature.query.count() == 0
    # The dataset in storage keeps it.
    assert len(stored(dataset)) == 1


# --- storing a signature obtained elsewhere --------------------------------

def test_store_signature(client, dataset_of_sleepy, provider, sleepy_token):
    """sleepy, who cannot register datasets, got a token from the identity
    provider; the token is the authorization."""
    dataset = dataset_of_sleepy
    before = admin_metadata_bytes(dataset)
    record = orcid_record(provider, dataset)

    r = client.post(
        url(dataset), headers=headers(sleepy_token), data=json.dumps(record))
    assert r.status_code == 201, r.get_data(as_text=True)
    signature = r.get_json()
    name = dtoolcore.signature.signature_name(record["token"])
    assert signature == {
        "name": name,
        "role": "creator",
        "scheme": "orcid",
        "subject": SLEEPY_ID,
        "issuer": ORCID,
        "signed_at": SIGNED_AT,
        "readme_changed": False,
        "statement": record["statement"],
        "token": record["token"],
    }

    # The dataset in storage carries the signature, the index follows.
    assert stored(dataset) == {name: record}
    assert admin_metadata_bytes(dataset) == before
    assert listed(client, sleepy_token, dataset)["signatures"] == [signature]
    assert [s.name for s in indexed(dataset).signatures] == [name]

    # Storing it again does not add a second copy.
    r = client.post(
        url(dataset), headers=headers(sleepy_token), data=json.dumps(record))
    assert r.status_code == 201, r.get_data(as_text=True)
    assert r.get_json() == signature
    assert len(stored(dataset)) == 1
    assert len(indexed(dataset).signatures) == 1


def test_signatures_that_are_not_stored(
        client, dataset, base_uri, provider, grumpy_token):
    other = create_dataset(base_uri, "other")
    other_key = rsa.generate_private_key(65537, 2048)
    valid = orcid_record(provider, dataset, GRUMPY_ID)
    statement = valid["statement"]
    nonce = dtoolcore.signature.statement_nonce(statement)
    sub = "0000-0002-1825-0097"

    not_valid = [
        # for another identity
        dict(valid, token=provider.provider_token(
            "0000-0001-5109-3700", nonce)),
        # for another statement
        dict(valid, token=provider.provider_token(sub, "other")),
        dict(valid, statement=dict(statement, role="curator")),
        dict(valid, statement={
            k: v for k, v in statement.items() if k != "readme_digest"}),
        # for another dataset
        orcid_record(provider, other, GRUMPY_ID),
        # not signed by the identity provider
        dict(valid, token=provider.provider_token(sub, nonce, key=other_key)),
        # issued by someone this server does not know
        dict(valid, issuer="https://evil.example.org"),
        # issued by the provider, passed off as issued by the server
        dict(valid, issuer=SERVER),
        # not well formed
        dict(valid, token="not-a-token"),
        dict(valid, statement=dict(statement, extra="x")),
        {"statement": statement, "issuer": ORCID},
        {"issuer": ORCID, "token": valid["token"]},
        {},
    ]
    for record in not_valid:
        r = client.post(
            url(dataset), headers=headers(grumpy_token),
            data=json.dumps(record))
        assert r.status_code == 400, (record, r.get_data(as_text=True))
    assert stored(dataset) == {}
    assert indexed(dataset).signatures == []

    unknown = f"/signatures/{quote(base_uri + '/does-not-exist', safe='')}"
    r = client.post(
        unknown, headers=headers(grumpy_token), data=json.dumps(valid))
    assert r.status_code == 404

    r = client.post(
        url(dataset), headers=headers(grumpy_token), data=json.dumps(valid))
    assert r.status_code == 201, r.get_data(as_text=True)


def test_store_signature_from_python(dataset, provider, client):
    from dservercore.signatures import (
        get_signatures,
        statement_for_uri,
        store_signature,
    )

    identity = {"scheme": "orcid", "id": GRUMPY_ID}
    statement = statement_for_uri(dataset.uri, identity)
    assert statement == statement_of(dataset, GRUMPY_ID)
    token = provider.provider_token(
        "0000-0002-1825-0097", dtoolcore.signature.statement_nonce(statement))

    signature = store_signature(dataset.uri, statement, ORCID, token)
    assert signature["subject"] == GRUMPY_ID
    assert get_signatures(dataset.uri)["signatures"] == [signature]

    base_uri = dataset.uri.rsplit("/", 1)[0]
    with pytest.raises(UnknownURIError):
        store_signature(base_uri + "/does-not-exist", statement, ORCID, token)
    with pytest.raises(UnknownURIError):
        statement_for_uri(base_uri + "/does-not-exist", identity)
    with pytest.raises(UnknownURIError):
        get_signatures(base_uri + "/does-not-exist")
    with pytest.raises(ValidationError):
        store_signature(dataset.uri, statement, SERVER, token)
    with pytest.raises(ValidationError):
        statement_for_uri(dataset.uri, identity, role="curator")
    with pytest.raises(ValidationError):
        statement_for_uri(dataset.uri, {"scheme": "orcid", "id": " "})


# --- signing with the signature of the server ------------------------------

def test_server_signs_for_uploader(client, dataset, provider, grumpy_token):
    """The dataset names no creator: who uploaded it signs as creator."""
    before = admin_metadata_bytes(dataset)

    r = request_signature(client, grumpy_token, dataset)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["signing_url"] is None
    signature = r.get_json()["signature"]
    assert set(signature) == SIGNATURE_KEYS
    assert signature["role"] == "creator"
    assert signature["scheme"] == "orcid"
    assert signature["subject"] == GRUMPY_ID
    assert signature["issuer"] == SERVER
    assert signature["readme_changed"] is False

    # The signature is in the dataset, and anyone with the public key of
    # the server can check it against the dataset.
    record = stored(dataset)[signature["name"]]
    assert record == {
        "statement": signature["statement"], "issuer": SERVER,
        "token": signature["token"]}
    assert record["statement"] == statement_of(dataset, GRUMPY_ID)
    claims = jwt.decode(
        record["token"], provider.server_key.public_key(),
        algorithms=["RS256"])
    assert claims["sub"] == GRUMPY_ID
    assert claims["nonce"] == dtoolcore.signature.statement_nonce(
        record["statement"])
    assert claims["iat"] == signature["signed_at"]

    # Signing writes nothing but the signature.
    assert admin_metadata_bytes(dataset) == before
    assert dtoolcore.DataSet.from_uri(dataset.uri).creator == {}
    assert indexed(dataset).creator_id is None

    summary = {key: signature[key] for key in SUMMARY_KEYS}
    assert search_hit(client, grumpy_token, dataset)["signatures"] \
        == [summary]
    assert list_hit(client, grumpy_token, dataset)["signatures"] == [summary]
    assert listed(client, grumpy_token, dataset)["signatures"] == [signature]


def test_only_the_uploader_signs_a_dataset_naming_no_creator(
        client, dataset, provider, sleepy_token, snowwhite_token,
        grumpy_token):
    # sleepy can see the dataset, snow-white is an administrator; both
    # logged in with an identity, neither uploaded the dataset.
    for token in (sleepy_token, snowwhite_token):
        for method in (None, "server", "provider"):
            r = request_signature(client, token, dataset, method=method)
            assert r.status_code == 403
    assert stored(dataset) == {}

    # The uploader needs an identity to sign with.
    del provider.identities["grumpy"]
    assert request_signature(client, grumpy_token, dataset).status_code == 403
    provider.identities["grumpy"] = GRUMPY_ID
    assert request_signature(client, grumpy_token, dataset).status_code == 200
    assert len(stored(dataset)) == 1


def test_only_the_named_creator_signs(
        client, dataset_of_sleepy, grumpy_token, sleepy_token,
        snowwhite_token):
    """grumpy uploaded the dataset for sleepy: nobody signs for somebody
    else, neither the uploader nor an administrator."""
    dataset = dataset_of_sleepy
    before = admin_metadata_bytes(dataset)

    for token in (grumpy_token, snowwhite_token):
        r = request_signature(client, token, dataset, method="server")
        assert r.status_code == 403
    assert stored(dataset) == {}
    assert indexed(dataset).signatures == []

    # sleepy cannot even register datasets.
    r = request_signature(client, sleepy_token, dataset, role="creator")
    assert r.status_code == 200, r.get_data(as_text=True)
    signature = r.get_json()["signature"]
    assert signature["subject"] == SLEEPY_ID
    assert list(stored(dataset)) == [signature["name"]]
    assert admin_metadata_bytes(dataset) == before
    assert indexed(dataset).uploaded_by == "grumpy"


def test_may_sign(tmp_app_with_users, client, dataset, dataset_of_sleepy):
    from dservercore.signatures import may_sign, sign_by_server

    grumpy = {"scheme": "orcid", "id": GRUMPY_ID}
    sleepy = {"scheme": "orcid", "id": SLEEPY_ID}
    snowwhite = {"scheme": "orcid", "id": SNOWWHITE_ID}

    assert may_sign("grumpy", grumpy, dataset.uri)
    assert not may_sign("grumpy", None, dataset.uri)
    assert not may_sign("grumpy", grumpy, dataset.uri, role="curator")
    assert not may_sign("sleepy", sleepy, dataset.uri)
    assert not may_sign("snow-white", snowwhite, dataset.uri)
    assert not may_sign(None, grumpy, dataset.uri)

    assert may_sign("sleepy", sleepy, dataset_of_sleepy.uri)
    assert may_sign(None, sleepy, dataset_of_sleepy.uri)
    assert not may_sign("grumpy", grumpy, dataset_of_sleepy.uri)
    assert not may_sign("snow-white", snowwhite, dataset_of_sleepy.uri)

    with pytest.raises(UnknownURIError):
        may_sign("grumpy", grumpy, dataset.uri + "-unknown")

    with pytest.raises(AuthorizationError):
        sign_by_server(dataset_of_sleepy.uri, grumpy, "grumpy")
    # Outside a request there is no user at all.
    with tmp_app_with_users.app_context():
        with pytest.raises(AuthorizationError):
            sign_by_server(dataset.uri)
    signature = sign_by_server(dataset_of_sleepy.uri, sleepy, "sleepy")
    assert signature["subject"] == SLEEPY_ID


def test_requests_that_cannot_be_served(
        client, dataset, base_uri, grumpy_token):
    assert request_signature(
        client, grumpy_token, dataset, method="magic").status_code == 400
    assert request_signature(
        client, grumpy_token, dataset, role="curator").status_code == 400
    # The identity provider of this server does not sign.
    assert request_signature(
        client, grumpy_token, dataset, method="provider").status_code == 400
    assert stored(dataset) == {}

    r = client.post(
        f"/signatures/{quote(base_uri + '/does-not-exist', safe='')}/request",
        headers=headers(grumpy_token), data=json.dumps({}))
    assert r.status_code == 404


def test_server_that_cannot_sign(client, dataset, provider, grumpy_token):
    provider.sign = lambda identity, nonce: None
    r = request_signature(client, grumpy_token, dataset)
    assert r.status_code == 400
    assert stored(dataset) == {}


# --- signing with the signature of the identity provider -------------------

def test_provider_signs_in_web_browser_and_server_signs_too(
        client, dataset, provider, grumpy_token):
    from dservercore.signatures import statement_for_uri, store_signature

    provider.provider_signs = True
    before = admin_metadata_bytes(dataset)

    for method in (None, "provider"):
        r = request_signature(
            client, grumpy_token, dataset, method=method,
            return_url="https://webapp.example.org/")
        assert r.status_code == 202, r.get_data(as_text=True)
        assert r.get_json()["signature"] is None
        assert r.get_json()["signing_url"].startswith(SERVER + "/auth/")
    assert stored(dataset) == {}

    # The extension builds the statement, sends the user to the identity
    # provider, which signs the nonce of the statement, and hands statement
    # and token to the core.
    statement = statement_for_uri(
        dataset.uri, {"scheme": "orcid", "id": GRUMPY_ID})
    token = provider.provider_token(
        "0000-0002-1825-0097", dtoolcore.signature.statement_nonce(statement))
    by_provider = store_signature(dataset.uri, statement, ORCID, token)
    assert by_provider["issuer"] == ORCID
    assert by_provider["signed_at"] == SIGNED_AT
    assert by_provider["token"] == token

    # The user may still ask the server to sign: a second signature of the
    # same person by another issuer.
    r = request_signature(client, grumpy_token, dataset, method="server")
    assert r.status_code == 200, r.get_data(as_text=True)
    by_server = r.get_json()["signature"]
    assert by_server["issuer"] == SERVER
    assert by_server["name"] != by_provider["name"]

    assert set(stored(dataset)) == {by_provider["name"], by_server["name"]}
    assert listed(client, grumpy_token, dataset)["signatures"] \
        == [by_provider, by_server]
    assert [s["issuer"] for s in search_hit(
        client, grumpy_token, dataset)["signatures"]] == [ORCID, SERVER]
    assert admin_metadata_bytes(dataset) == before


def test_several_people_sign(
        client, dataset_of_sleepy, provider, sleepy_token, grumpy_token):
    """Any number of signatures can be added; none replaces another."""
    dataset = dataset_of_sleepy
    before = admin_metadata_bytes(dataset)

    r = request_signature(client, sleepy_token, dataset)
    assert r.status_code == 200, r.get_data(as_text=True)
    by_server = r.get_json()["signature"]

    # grumpy holds a token of the identity provider for a statement about
    # the dataset: the token is the authorization.
    r = client.post(
        url(dataset), headers=headers(grumpy_token),
        data=json.dumps(orcid_record(provider, dataset, GRUMPY_ID)))
    assert r.status_code == 201, r.get_data(as_text=True)
    of_grumpy = r.get_json()

    r = client.post(
        url(dataset), headers=headers(sleepy_token),
        data=json.dumps(orcid_record(provider, dataset, SLEEPY_ID, iat=5)))
    assert r.status_code == 201, r.get_data(as_text=True)
    by_provider = r.get_json()

    signatures = listed(client, grumpy_token, dataset)["signatures"]
    # Ordered by time of signing.
    assert signatures == [by_provider, of_grumpy, by_server]
    assert [(s["subject"], s["issuer"]) for s in signatures] == [
        (SLEEPY_ID, ORCID), (GRUMPY_ID, ORCID), (SLEEPY_ID, SERVER)]
    assert len(stored(dataset)) == 3
    assert len(search_hit(client, grumpy_token, dataset)["signatures"]) == 3
    assert len(list_hit(client, grumpy_token, dataset)["signatures"]) == 3
    assert admin_metadata_bytes(dataset) == before


# --- the README after signing ----------------------------------------------

def test_readme_change_does_not_break_a_signature(
        client, dataset, provider, grumpy_token):
    r = request_signature(client, grumpy_token, dataset)
    assert r.status_code == 200, r.get_data(as_text=True)
    signature = r.get_json()["signature"]
    assert signature["readme_changed"] is False
    assert "readme_digest" in signature["statement"]

    # A signature that does not record the README it was made for.
    statement = statement_of(dataset, GRUMPY_ID)
    del statement["readme_digest"]
    r = client.post(
        url(dataset), headers=headers(grumpy_token),
        data=json.dumps({
            "statement": statement, "issuer": ORCID,
            "token": provider.provider_token(
                "0000-0002-1825-0097",
                dtoolcore.signature.statement_nonce(statement))}))
    assert r.status_code == 201, r.get_data(as_text=True)
    assert r.get_json()["readme_changed"] is None

    r = client.put(
        f"/readmes/{quote(dataset.uri, safe='')}",
        headers=headers(grumpy_token),
        data=json.dumps({"readme": "---\ndescription: changed"}))
    assert r.status_code == 200, r.get_data(as_text=True)

    signatures = listed(client, grumpy_token, dataset)["signatures"]
    assert [s["readme_changed"] for s in signatures] == [None, True]
    assert signatures[1] == dict(signature, readme_changed=True)

    # Re-indexing the dataset with its new README keeps the signatures.
    assert register(
        client, grumpy_token, dataset, dataset.uri.rsplit("/", 1)[0]
    ).status_code == 200
    signatures = listed(client, grumpy_token, dataset)["signatures"]
    assert [s["readme_changed"] for s in signatures] == [None, True]
    assert len(search_hit(client, grumpy_token, dataset)["signatures"]) == 2

    # A signature made now is for the README as it is now.
    r = request_signature(client, grumpy_token, dataset)
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json()["signature"]["readme_changed"] is False


# --- signing for the uploader ----------------------------------------------

def _as(app, token, function, *args):
    from flask_jwt_extended import verify_jwt_in_request

    with app.test_request_context(headers=headers(token)):
        verify_jwt_in_request()
        return function(*args)


def test_sign_for_uploader_who_is_the_named_creator(
        tmp_app_with_users, client, dataset_of_sleepy, sleepy_token):
    from dservercore.signatures import sign_for_uploader

    dataset = dataset_of_sleepy
    before = admin_metadata_bytes(dataset)
    signature = _as(
        tmp_app_with_users, sleepy_token, sign_for_uploader, dataset.uri)

    assert signature["subject"] == SLEEPY_ID
    assert signature["issuer"] == SERVER
    assert list(stored(dataset)) == [signature["name"]]
    assert admin_metadata_bytes(dataset) == before

    # Once is enough.
    assert _as(tmp_app_with_users, sleepy_token, sign_for_uploader,
               dataset.uri) is None
    assert len(stored(dataset)) == 1


def test_sign_for_uploader_does_not_sign_a_dataset_naming_nobody(
        tmp_app_with_users, client, dataset, grumpy_token):
    """grumpy uploaded the dataset and may sign it, but has to ask to."""
    from dservercore.signatures import sign_for_uploader

    assert _as(tmp_app_with_users, grumpy_token, sign_for_uploader,
               dataset.uri) is None
    assert stored(dataset) == {}
    assert indexed(dataset).signatures == []

    assert request_signature(
        client, grumpy_token, dataset, method="server").status_code == 200
    assert len(stored(dataset)) == 1


def test_sign_for_uploader_does_not_sign_for_the_named_creator(
        tmp_app_with_users, client, dataset_of_sleepy, grumpy_token):
    """grumpy uploads a dataset that names sleepy as its creator."""
    from dservercore.signatures import sign_for_uploader

    assert _as(tmp_app_with_users, grumpy_token, sign_for_uploader,
               dataset_of_sleepy.uri) is None
    assert stored(dataset_of_sleepy) == {}
    assert indexed(dataset_of_sleepy).signatures == []


def test_sign_for_uploader_never_raises(
        tmp_app_with_users, client, dataset_of_sleepy, provider,
        sleepy_token):
    from dservercore.signatures import sign_for_uploader

    dataset = dataset_of_sleepy
    # Not a registered dataset.
    assert _as(tmp_app_with_users, sleepy_token, sign_for_uploader,
               dataset.uri + "-unknown") is None
    # Outside a request there is no user at all.
    with tmp_app_with_users.app_context():
        assert sign_for_uploader(dataset.uri) is None
    # A login that does not establish an identity.
    del provider.identities["sleepy"]
    assert _as(tmp_app_with_users, sleepy_token, sign_for_uploader,
               dataset.uri) is None
    assert stored(dataset) == {}


# --- identities and keys ---------------------------------------------------

def test_identity_of_the_user(client, provider, grumpy_token,
                              snowwhite_token, noone_token):
    r = client.get("/identity/me", headers=headers(grumpy_token))
    assert r.status_code == 200
    assert r.get_json() == {
        "scheme": "orcid", "id": GRUMPY_ID,
        "signing_methods": ["server"]}

    provider.provider_signs = True
    r = client.get("/identity/me", headers=headers(grumpy_token))
    assert r.get_json()["signing_methods"] == ["provider", "server"]

    del provider.identities["snow-white"]
    r = client.get("/identity/me", headers=headers(snowwhite_token))
    assert r.get_json() == {
        "scheme": None, "id": None, "signing_methods": []}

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
    assert TokenGenerator().signing_url("file:///x") is None
    assert IdentityProviderABC.provider_signs is False


def test_old_creator_routes_are_gone(client, dataset, grumpy_token):
    r = client.get(
        f"/creators/{quote(dataset.uri, safe='')}",
        headers=headers(grumpy_token))
    assert r.status_code == 404
