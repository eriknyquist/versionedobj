import json
import copy
import inspect

from versionedobj.exceptions import InvalidVersionAttributeError, InputValidationError
from versionedobj.utils import _ObjField, _iter_obj_attrs, _walk_obj_attrs, _is_instance_field, _obj_to_dict, _hash_value, _copy_value


def add_migration(migration_func, cls, from_version, to_version):
    """
    Add a migration function to an object class. Use this function to register a
    migration function that should be used for migrating an object from one version
    to another. This is an equivalent alternative to the versionedobj.object.migration
    decorator.

    :param callable migration_func: Function to call to perform the migration
    :param cls: Class object to add migration to
    :param from_version: Version to migrate from. If you are migrating an object that\
        previously had no version number, use 'None' here.
    :param to_version: Version to migrate to
    """
    if not hasattr(cls, 'version'):
        raise ValueError("Cannot add migration to un-versioned object. Add a 'version' attribute.")

    cls._vobj__migrations.append((from_version, to_version, migration_func))


def migration(cls, from_version, to_version):
    """
    Decorator for adding a migration function to an object class. Use this
    decorator on any function or method that should be used for migrating an
    object from one version to another. This is an equivalent alternative to the
    versionedobject.object.add_migration function.

    :param cls: Class object to add migration to
    :param from_version: Version to migrate from. If you are migrating an object that\
        previously had no version number, use 'None' here.
    :param to_version: Version to migrate to
    """
    def _inner_migration(migration_func):
        add_migration(migration_func, cls, from_version, to_version)
        return migration_func

    return _inner_migration


class MigrationResult(object):
    """
    Value returned by Serializer.from_dict, Serializer.from_file, and Serializer.from_json methods,
    if the object was migrated from a different version. If the migration fails, then this is
    available in the 'result' attribute of the MigrationError that is raised.

    :ivar old_version: the object version before migration was attempted
    :ivar target_version: the target version of the migration (current version)
    :ivar version_reached: the actual object version after migration (this should\
        match target_version after a successful migration)
    :ivar bool success: True if migration was successful, false otherwise
    """
    def __init__(self, old_version, target_version, version_reached, success):
        self.old_version = old_version
        self.target_version = target_version
        self.version_reached = version_reached
        self.success = success


class CustomValue(object):
    """
    Abstract class that can be sub-classed if you want to serialize/deserialize
    a custom class that the standard JSON parser is not handling the way you want
    """
    def to_dict(self):
        """
        Convert this object instance to something that is suitable for json.dump

        :return: object instance data as a dict, or a single value
        :rtype: any object
        """
        raise NotImplementedError()

    def from_dict(self, attrs):
        """
        Load this object instance with values from a dict returned by json.load

        :param dict attrs: object instance data
        """
        raise NotImplementedError()

    def _vobj__prepare_load(self, attrs):
        """
        Optionally check and prepare data for loading, without changing this object instance

        :return: function which performs the load using the prepared data, and cannot fail,\
            or None if this is not supported, and from_dict must be used instead
        """
        return None


def _copy_default_value(val):
    """
    Copy a default value, so that changing the value on an object instance does not
    affect the class attribute or any other instances
    """
    try:
        return copy.deepcopy(val)
    except (TypeError, copy.Error):
        if isinstance(val, CustomValue):
            raise

        # Some objects cannot be copied (e.g. locks and modules), these must be shared
        return val


def _find_explicit_values(obj, default_obj, parents=()):
    """
    Find all values that were explicitly set on an object instance

    :param obj: VersionedObject instance to look for values in
    :param default_obj: Unmodified instance of the same class, to compare with
    :param parents: Names of parent objects

    :return: List of _ObjField instances for all values that are different
    """
    ret = []
    for n in obj.__dict__:
        if not _is_instance_field(obj, n):
            continue

        val = obj.__dict__[n]
        default_val = default_obj.__dict__.get(n)

        if isinstance(val, VersionedObject) and val.__class__ is default_val.__class__:
            ret.extend(_find_explicit_values(val, default_val, (*parents, n)))
        elif n not in default_obj.__dict__ or type(val) is not type(default_val) or val != default_val:
            ret.append(_ObjField(list(parents), n, _copy_default_value(val)))

    return ret


def _versioned_classes(cls):
    """
    Get a list containing the given class and all VersionedObject classes that it inherits
    from (not including VersionedObject itself), in method resolution order
    """
    return [c for c in cls.__mro__ if issubclass(c, VersionedObject) and c is not VersionedObject]


def _iter_class_fields(cls):
    """
    Generator that iterates over the name and default value of all fields defined by a
    VersionedObject class, including inherited fields. Fields from base classes come first.
    Methods, properties and other descriptors are not fields, and are skipped.
    """
    # Collect the raw attribute values, since getattr would invoke any descriptors
    attrs = {}
    for c in reversed(cls.__mro__):
        attrs.update(c.__dict__)

    seen = set()
    for c in reversed(_versioned_classes(cls)):
        for n in _iter_obj_attrs(c):
            if n in seen:
                continue

            seen.add(n)
            val = attrs[n]
            if not hasattr(type(val), '__get__'):
                yield n, val


def _find_migration_path(migrations, from_version, to_version):
    """
    Find the migrations needed to get from one version to another, regardless of the order
    they were added in. If there are multiple ways to get there, then migrations that were
    added first are preferred.

    :param list migrations: List of (from_version, to_version, migration_func) tuples
    :return: List of migrations to perform, in order. If to_version cannot be reached, then\
        this is the longest list of migrations that was found.
    """
    longest_path = []
    visited = [] # Not a set, since versions can be any object, and might not be hashable
    stack = [(from_version, [])]

    while stack:
        version, path = stack.pop()
        if version == to_version:
            return path

        if version in visited:
            continue

        visited.append(version)
        if len(path) > len(longest_path):
            longest_path = path

        # Reversed, so that the migration that was added first is popped first
        for m in reversed(migrations):
            if m[0] == version:
                stack.append((m[1], path + [m]))

    return longest_path


class __Meta(type):
    """
    Metaclass for VersionedObject, creates the 'migrations' class attribute, and keeps track
    of values that were explicitly set on nested object instances in class attributes
    """
    def __new__(cls, name, bases, dic):
        dic['_vobj__migrations'] = []
        dic['_vobj__explicit_values'] = {}
        ret = super().__new__(cls, name, bases, dic)

        for n, val in dic.items():
            ret._vobj__save_explicit_values(n, val)

        return ret

    def __setattr__(cls, name, val):
        super().__setattr__(name, val)
        cls._vobj__save_explicit_values(name, val)

    def _vobj__save_explicit_values(cls, name, val):
        # Only the explicitly set values are saved, instead of using a copy of the nested object
        # to create new instances, so that all other values are always the current defaults
        explicit_values = cls.__dict__['_vobj__explicit_values']
        explicit_values.pop(name, None)

        if isinstance(type(val), type(cls)):
            values = _find_explicit_values(val, type(val)())
            if values:
                explicit_values[name] = values


class VersionedObject(metaclass=__Meta):
    """
    Versioned object class supporting saving/loading to/from JSON files, and
    migrating older files to the current version
    """

    def __init__(self, initial_values={}):
        """
        :param dict initial_values: map of initial values. Keys are the field name, and values are\
            the initial values to set (these are copied). Use the full dot name for fields inside\
            nested objects (e.g. "nested.field"), or provide an instance to replace a whole nested object.

        :raises versionedobj.exceptions.InputValidationError: if a name is not a field in this\
            object, or if the value for a nested object is not an instance of the same class
        """
        self._vobj__populate_instance()

        # Set alternate initial values, if any
        if initial_values:
            self._vobj__set_initial_values(initial_values)

    def __contains__(self, item):
        for field in _walk_obj_attrs(self):
            if field.get_obj_field(self) == item:
                return True

        return False

    def __str__(self):
        attrs = _obj_to_dict(self)
        try:
            json_str = json.dumps(attrs, default=repr)
        except (TypeError, ValueError):
            # Can't be represented as JSON at all, e.g. a dict with keys that are not strings
            json_str = repr(attrs)

        if len(json_str) > 36:
            json_str = json_str[:30] + ' ... }'

        return f"{self.__class__.__name__}({json_str})"

    def __repr__(self):
        return self.__str__()

    def __eq__(self, other):
        if self.__class__ != other.__class__:
            return False

        seen_in_other = {}
        for field in _walk_obj_attrs(self):
            seen_in_other[field.dot_name()] = False

        for field in _walk_obj_attrs(other):
            seen_in_other[field.dot_name()] = True
            other_val = field.get_obj_field(other)

            try:
                self_val = field.get_obj_field(self)
            except AttributeError:
                return False

            if other_val != self_val:
                return False

        for n in seen_in_other:
            if not seen_in_other[n]:
                return False

        return True

    def __hash__(self):
        # Must be consistent with __eq__, objects that are equal must have the same hash
        fields = frozenset((f.dot_name(), _hash_value(f.value)) for f in _walk_obj_attrs(self))
        return hash((self.__class__, fields))

    def __len__(self):
        return sum(1 for _ in _walk_obj_attrs(self))

    def _vobj__set_initial_values(self, initial_values):
        for name in initial_values:
            if not isinstance(name, str):
                raise InputValidationError(f"Attribute names must be strings, got {name!r}")

        # Set the least nested names first, so that a nested object can be replaced, and
        # values inside the new object can also be set
        for name in sorted(initial_values, key=lambda n: n.count('.')):
            obj = self
            *parents, fieldname = name.split('.')

            for n in parents:
                obj = obj.__dict__[n] if _is_instance_field(obj, n) else None
                if not isinstance(obj, VersionedObject):
                    break

            if not isinstance(obj, VersionedObject) or not _is_instance_field(obj, fieldname):
                raise InputValidationError(f"{self.__class__.__name__} object has no attribute '{name}'")

            value = initial_values[name]
            current_value = obj.__dict__[fieldname]

            if isinstance(current_value, VersionedObject) and value.__class__ is not current_value.__class__:
                raise InputValidationError(f"Value for '{name}' must be a {current_value.__class__.__name__} "
                                           f"instance, got {type(value).__name__}")

            setattr(obj, fieldname, _copy_value(value))

    def _vobj__populate_instance(self):
        for n, val in _iter_class_fields(self.__class__):
            vobj_class = None
            if isinstance(val, VersionedObject):
                vobj_class = val.__class__
            elif inspect.isclass(val) and issubclass(val, VersionedObject):
                vobj_class = val
            else:
                val = _copy_default_value(val)

            if vobj_class:
                if hasattr(val, 'version'):
                    raise InvalidVersionAttributeError(f"{vobj_class.__name__} cannot have a version attribute. "
                                                        "Only the top-level object can have a version attribute.")

                explicit_values = self._vobj__get_explicit_values(n) if isinstance(val, VersionedObject) else []
                val = vobj_class()
                for field in explicit_values:
                    _ObjField(field.parents, field.fieldname, _copy_default_value(field.value)).set_obj_field(val)

            setattr(self, n, val)

    @classmethod
    def _vobj__get_explicit_values(cls, name):
        for c in _versioned_classes(cls):
            if name in c.__dict__:
                return c.__dict__['_vobj__explicit_values'].get(name, [])

        return []

    @classmethod
    def _vobj__all_migrations(cls):
        """
        Get all migrations that apply to this class. If the version attribute is inherited,
        then so are the migrations of the base classes it is inherited through. A class
        that defines its own version has its own version history, and only uses its own migrations.
        """
        migrations = []
        for c in _versioned_classes(cls):
            migrations.extend(c._vobj__migrations)
            if 'version' in c.__dict__:
                break

        return migrations

    @classmethod
    def _vobj__migrate(cls, version, attrs):
        old_version = attrs.get('version', None)
        version_before_migration = old_version
        current_version = old_version

        result = None

        if old_version != version:
            result = MigrationResult(old_version, version, None, True)

            # Migration functions typically modify the dict they are given, so work
            # on a copy to avoid changing the caller's data
            attrs = copy.deepcopy(attrs)

            # Attempt migrations
            migrations = cls._vobj__all_migrations()
            for _, toversion, migrate in _find_migration_path(migrations, old_version, version):
                attrs = migrate(attrs)
                current_version = toversion

            if current_version != version:
                result.success = False

            result.version_reached = current_version

        return result, attrs

    def __getitem__(self, key):
        try:
            field = _ObjField.from_dot_name(key, self)
            val = field.get_obj_field(self)
        except AttributeError:
            msg = f"{self.__class__.__name__} object has no attribute '{key}'"
            raise KeyError(msg) from None

        return val

    def __setitem__(self, key, value):
        try:
            field = _ObjField.from_dot_name(key, self)
        except AttributeError:
            msg = f"{self.__class__.__name__} object has no attribute '{key}'"
            raise KeyError(msg) from None

        field.value = value
        field.set_obj_field(self)

    def __iter__(self):
        for field in _walk_obj_attrs(self):
            yield field.dot_name()

_ObjField.set_obj_class(VersionedObject)


