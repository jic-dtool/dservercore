"""Database models and derived schemas"""
import datetime
from marshmallow import fields, pre_dump
import dtoolcore.utils
from dservercore import ma
from dservercore import sql_db as db

search_permissions = db.Table(
    "search_permissions",
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
    db.Column(
        "base_uri_id", db.Integer, db.ForeignKey("base_uri.id"), primary_key=True
    ),
)

register_permissions = db.Table(
    "register_permissions",
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
    db.Column(
        "base_uri_id", db.Integer, db.ForeignKey("base_uri.id"), primary_key=True
    ),
)


class FloatDateTimeField(fields.Field):
    """Always serialize datetime to float timestamp, and deserialize assuming UTC."""

    def _serialize(self, value, attr, obj, **kwargs):
        if value is None:
            return None
        # Timestamps that the search plugin stores as given (the creator
        # identity) are numbers already.
        if isinstance(value, (int, float)):
            return float(value)
        return dtoolcore.utils.timestamp(value)

    def _deserialize(self, value, attr, data, **kwargs):
        if value is None:
            return None
        # Naive UTC datetime: dtoolcore.utils.timestamp() in _serialize
        # only accepts naive datetimes.
        return datetime.datetime.fromtimestamp(
            float(value), datetime.timezone.utc).replace(tzinfo=None)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), index=True, unique=True)
    display_name = db.Column(db.String(255), nullable=True)  # Optional human-readable name
    is_admin = db.Column(db.Boolean(), nullable=False, default=False)
    search_base_uris = db.relationship(
        "BaseURI", secondary=search_permissions, back_populates="search_users"
    )
    register_base_uris = db.relationship(
        "BaseURI", secondary=register_permissions, back_populates="register_users"
    )

    def __repr__(self):
        return "<User {}, is_admin={}>".format(self.username, self.is_admin)

    def as_dict(self):
        """Return user using dictionary representation."""
        return {
            "username": self.username,
            "display_name": self.display_name,
            "is_admin": self.is_admin,
            "search_permissions_on_base_uris": [
                u.base_uri for u in self.search_base_uris
            ],
            "register_permissions_on_base_uris": [
                u.base_uri for u in self.register_base_uris
            ],
        }


# How long can a base URI be?
# Amazon s3 bucket names are 3-63 characters.
# Microsoft Azure storage account names are 3 to 24 characters.
class BaseURI(db.Model):
    __tablename__ = "base_uri"
    id = db.Column(db.Integer, primary_key=True)
    base_uri = db.Column(db.String(1024), index=True, unique=True)
    search_users = db.relationship(
        "User", secondary=search_permissions, back_populates="search_base_uris"
    )
    register_users = db.relationship(
        "User", secondary=register_permissions, back_populates="register_base_uris"
    )
    datasets = db.relationship("Dataset", back_populates="base_uri")

    def __repr__(self):
        return "<BaseURI {}>".format(self.base_uri)

    def as_dict(self):
        """Return base URI using dictionary representation."""
        return {
            "base_uri": self.base_uri,
            "users_with_search_permissions": [u.username for u in self.search_users],
            "users_with_register_permissions": [
                u.username for u in self.register_users
            ],
        }


# How long can a URI be?
# How long can a dataset name be?
#   => dtool-create enforces names that are max 80 chars
class Dataset(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    base_uri_id = db.Column(db.Integer, db.ForeignKey("base_uri.id"), nullable=False)
    uri = db.Column(db.String(1024), index=True, unique=True, nullable=False)
    uuid = db.Column(db.String(36), index=True, nullable=False)
    name = db.Column(db.String(80), index=True, nullable=False)
    base_uri = db.relationship("BaseURI", back_populates="datasets")
    creator_username = db.Column(db.String(255), index=True, nullable=False)
    frozen_at = db.Column(db.DateTime(), nullable=False)
    created_at = db.Column(db.DateTime(), nullable=False)
    number_of_items = db.Column(db.Integer)
    size_in_bytes = db.Column(db.BigInteger)
    # Server-asserted registration provenance: the authenticated identity
    # that registered the dataset (e.g. ORCID), as opposed to the
    # client-claimed creator_username. NULL for registrations performed
    # outside an authenticated request (CLI, indexer, webhooks).
    uploaded_by = db.Column(db.String(255), index=True, nullable=True)
    uploaded_at = db.Column(db.DateTime(), nullable=True)
    # Identity of the creator from the administrative metadata of the
    # dataset (see dtoolcore.identity), e.g. an ORCID iD, as opposed to the
    # creator_username, the name of some account on some machine. The
    # confirmation columns are only set if this server verified the
    # signature of the confirmation token.
    creator_scheme = db.Column(db.String(64), nullable=True)
    creator_id = db.Column(db.String(255), index=True, nullable=True)
    creator_set_at = db.Column(db.DateTime(), nullable=True)
    creator_confirmed_at = db.Column(db.DateTime(), nullable=True)
    creator_confirmation_issuer = db.Column(db.String(255), nullable=True)
    creator_confirmation_token = db.Column(db.Text(), nullable=True)

    def __repr__(self):
        return "<Dataset {}>".format(self.uri)

    def as_dict(self):
        """Return user using dictionary representation."""
        return {
            "base_uri": self.base_uri.base_uri,
            "uri": self.uri,
            "uuid": self.uuid,
            "name": self.name,
            "creator_username": self.creator_username,
            "frozen_at": dtoolcore.utils.timestamp(self.frozen_at),
            "created_at": dtoolcore.utils.timestamp(self.created_at),
            "number_of_items": self.number_of_items,
            "size_in_bytes": self.size_in_bytes,
            "uploaded_by": self.uploaded_by,
            "uploaded_at": (
                dtoolcore.utils.timestamp(self.uploaded_at)
                if self.uploaded_at is not None else None),
            "creator_scheme": self.creator_scheme,
            "creator_id": self.creator_id,
            "creator_set_at": (
                dtoolcore.utils.timestamp(self.creator_set_at)
                if self.creator_set_at is not None else None),
            "creator_confirmed_at": (
                dtoolcore.utils.timestamp(self.creator_confirmed_at)
                if self.creator_confirmed_at is not None else None),
            "creator_confirmation_issuer": self.creator_confirmation_issuer,
        }

    def creator_as_dict(self):
        """Return the creator identity, including the confirmation token."""
        creator = {
            key: value for key, value in self.as_dict().items()
            if key.startswith("creator_") and key != "creator_username"
        }
        creator["creator_confirmation_token"] = \
            self.creator_confirmation_token
        return creator


class BaseURISchema(ma.SQLAlchemyAutoSchema):
    class Meta:
        model = BaseURI
        exclude = ("id",)


class BaseURIWithPermissionsSchema(BaseURISchema):
    users_with_search_permissions = fields.List(fields.String)
    users_with_register_permissions = fields.List(fields.String)


class UserSchema(ma.SQLAlchemyAutoSchema):
    class Meta:
        model = User
        exclude = ("id",)


class UserUpdateSchema(ma.Schema):
    """Schema for partial user updates (PATCH)."""
    is_admin = fields.Boolean(load_default=None)
    display_name = fields.String(load_default=None, allow_none=True)


class UserWithPermissionsSchema(UserSchema):
    """User schema including permission fields.

    This schema handles two cases:
    - User model objects: returned directly from paginated queries (e.g., GET /users)
    - Dict objects: returned from user.as_dict() via get_user_info() (e.g., GET /users/<username>)

    The User model stores permissions as relationships (search_base_uris, register_base_uris)
    to BaseURI objects, while the API returns them as lists of base URI strings. The as_dict()
    method performs this conversion, but raw model objects need explicit field serialization.

    The @pre_dump hook converts User model objects to dicts before serialization, ensuring
    the permission relationships are properly transformed to string lists.
    """
    search_permissions_on_base_uris = fields.List(fields.String())
    register_permissions_on_base_uris = fields.List(fields.String())

    @pre_dump
    def convert_user_to_dict(self, obj, **kwargs):
        """Convert User model objects to dicts before serialization.

        This is needed because User model objects have permission relationships
        (search_base_uris, register_base_uris) that point to BaseURI objects,
        not the string lists expected by the API response.

        Dict objects (from user.as_dict()) pass through unchanged.
        """
        if isinstance(obj, User):
            return obj.as_dict()
        return obj


class DatasetSchema(ma.SQLAlchemyAutoSchema):
    class Meta:
        model = Dataset
        fields = (
            'base_uri',
            'created_at',
            'creator_username',
            'frozen_at',
            'name',
            'uri',
            'uuid',
            'number_of_items',
            'size_in_bytes',
            'uploaded_by',
            'uploaded_at',
            'creator_scheme',
            'creator_id',
            'creator_set_at',
            'creator_confirmed_at',
            'creator_confirmation_issuer')

    base_uri = fields.Method("get_base_uri_string")
    frozen_at = FloatDateTimeField()
    created_at = FloatDateTimeField()
    uploaded_at = FloatDateTimeField(allow_none=True)
    creator_set_at = FloatDateTimeField(allow_none=True)
    creator_confirmed_at = FloatDateTimeField(allow_none=True)

    def get_base_uri_string(self, obj):
        """Always serialize base_uri as string, no matter whether object is Dataset or simple dict"""
        if isinstance(obj, Dataset):
            return obj.base_uri.base_uri
        elif isinstance(obj, dict):
            return obj["base_uri"]
