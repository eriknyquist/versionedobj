import json
import copy
import functools
import inspect
from collections import namedtuple
from collections.abc import Mapping, MutableMapping, MutableSequence, MutableSet

from versionedobj.exceptions import InvalidVersionAttributeError, InputValidationError
from versionedobj.utils import _ObjField, _iter_obj_attrs, _walk_obj_attrs, _is_instance_field, _obj_to_dict, _hash_value, _copy_value, _get_class_info, _ClassInfo, _SIMPLE_TYPES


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


_MISSING = object()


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

    def __eq__(self, other):
        if self is other:
            return True

        if self.__class__ is not other.__class__:
            return NotImplemented

        try:
            return bool(self.to_dict() == other.to_dict())
        except NotImplementedError:
            return NotImplemented

    def __hash__(self):
        # Must be consistent with __eq__, objects that are equal must have the same hash
        try:
            return hash((self.__class__, _hash_value(self.to_dict())))
        except NotImplementedError:
            return object.__hash__(self)

    def _vobj__to_dict(self, copy_values):
        value = self.to_dict()
        return _copy_value(value) if copy_values else value

    def _vobj__prepare_load(self, attrs, copy_values):
        """
        Optionally check and prepare data for loading, without changing this object instance

        :param attrs: data to load
        :param bool copy_values: If False, then the data is not used by anything else, and does not\
            need to be copied
        :return: function which performs the load using the prepared data, and cannot fail,\
            or None if this is not supported, and from_dict must be used instead
        """
        return None


def _copy_default_value(val):
    """
    Copy a default value, so that changing the value on an object instance does not
    affect the class attribute or any other instances
    """
    cls = type(val)
    if cls in _SIMPLE_TYPES:
        return val

    # A lot faster than deepcopy, and does the same thing for lists of simple values
    if cls is list and all(type(v) in _SIMPLE_TYPES for v in val):
        return val.copy()

    try:
        return copy.deepcopy(val)
    except Exception:
        if isinstance(val, CustomValue):
            raise

        # Some objects cannot be copied (e.g. locks and modules), these must be shared
        return val


class _InitState(object):
    """
    Records how an object with a user-defined __init__ method was created, and the values it had
    afterwards. This is only used to find out what was changed later, so it is not copied or pickled.
    """
    def __init__(self, args=(), kwargs={}, snapshot=None):
        self.args = args
        self.kwargs = kwargs
        self.snapshot = snapshot

    def __reduce__(self):
        return (_InitState, ())


class _NestedDefault(object):
    """
    Everything needed to create new instances of a nested object, based on the instance
    that was provided as the default value
    """
    def __init__(self, obj):
        state = obj.__dict__.get('_vobj__init_state') or _InitState()
        self.args = [_copy_value(v) for v in state.args]
        self.kwargs = {n: _copy_value(state.kwargs[n]) for n in state.kwargs}
        self.obj_class = obj.__class__

        # Only values that were explicitly set are saved, instead of using a copy of the
        # object, so that all other values are always the current defaults
        self.explicit_values = _find_explicit_values(obj, self._construct)

    def _construct(self):
        args = [_copy_value(v) for v in self.args]
        kwargs = {n: _copy_value(self.kwargs[n]) for n in self.kwargs}
        return self.obj_class(*args, **kwargs)

    def create(self):
        ret = self._construct()
        for f in self.explicit_values:
            _ObjField(f.parents, f.fieldname, _copy_default_value(f.value)).set_obj_field(ret)

        return ret


_NestedSnapshot = namedtuple('_NestedSnapshot', ['obj', 'values'])


def _snapshot(obj):
    """
    Get a dict containing all current values in an object, including nested objects
    """
    return {n: _NestedSnapshot(v, _snapshot(v)) if isinstance(v, VersionedObject) else v for n, v in obj.__dict__.items()}


def _is_same_value(val1, val2):
    try:
        return val1 is val2 or (type(val1) is type(val2) and bool(val1 == val2))
    except Exception:
        # Some types can't be compared like this, e.g. numpy arrays
        return False


def _find_explicit_values(obj, construct, snapshot=None, parents=()):
    """
    Find all values that were explicitly set on an object instance, after it was created

    :param obj: VersionedObject instance to look for values in
    :param construct: Function that creates an instance in the same way that obj was created
    :param snapshot: Values that obj had after it was created, if known. This is needed for objects\
        with a user-defined __init__ method, which might generate different values every time.
    :param parents: Names of parent objects

    :return: List of _ObjField instances for all values that were set
    """
    state = obj.__dict__.get('_vobj__init_state')
    if state is not None and state.snapshot is not None:
        snapshot = state.snapshot
        construct = functools.partial(obj.__class__, *state.args, **state.kwargs)

    new_objs = []
    def get_new_value(name, index=0):
        while len(new_objs) <= index:
            new_objs.append(construct())

        return new_objs[index].__dict__.get(name)

    ret = []
    for n in obj.__dict__:
        if not _is_instance_field(obj, n):
            continue

        val = obj.__dict__[n]
        nested_snapshot = None

        if snapshot is None:
            new_val = get_new_value(n)
            is_nested = isinstance(val, VersionedObject) and val.__class__ is new_val.__class__
            # Nested objects are checked one value at a time below, comparing them here would be slow
            is_set = not is_nested and not _is_same_value(val, new_val)
        else:
            old_val = snapshot.get(n, _MISSING)
            is_nested = isinstance(val, VersionedObject) and isinstance(old_val, _NestedSnapshot) and old_val.obj is val
            if is_nested:
                nested_snapshot = old_val.values

            is_set = val is not old_val
            if not is_set and isinstance(val, (MutableSequence, MutableMapping, MutableSet, CustomValue)):
                # Same object, but the contents might have been changed. Ignore values that are
                # different every time, since these are generated by __init__
                new_val = get_new_value(n)
                is_set = not _is_same_value(val, new_val) and _is_same_value(new_val, get_new_value(n, 1))

        if is_nested:
            ret.extend(_find_explicit_values(val, functools.partial(get_new_value, n), nested_snapshot, (*parents, n)))
        elif is_set:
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


def _normalize_version(version):
    """
    Convert tuples to lists, since tuples are converted to lists when they are saved as JSON
    """
    if isinstance(version, (list, tuple)):
        return [_normalize_version(v) for v in version]

    return version


def _find_migration_path(migrations, from_version, to_version):
    """
    Find the migrations needed to get from one version to another, regardless of the order
    they were added in. If there are multiple ways to get there, then migrations that were
    added first are preferred.

    :param list migrations: List of (from_version, to_version, migration_func) tuples
    :return: List of migrations to perform, in order. If to_version cannot be reached, then\
        this is the longest list of migrations that was found.
    """
    to_version = _normalize_version(to_version)
    longest_path = []
    visited = [] # Not a set, since versions can be any object, and might not be hashable
    stack = [(from_version, [])]

    while stack:
        version, path = stack.pop()
        version = _normalize_version(version)
        if version == to_version:
            return path

        if version in visited:
            continue

        visited.append(version)
        if len(path) > len(longest_path):
            longest_path = path

        # Reversed, so that the migration that was added first is popped first
        for m in reversed(migrations):
            if _normalize_version(m[0]) == version:
                stack.append((m[1], path + [m]))

    return longest_path


class __Meta(type):
    """
    Metaclass for VersionedObject, creates the 'migrations' class attribute, and keeps track
    of values that were explicitly set on nested object instances in class attributes
    """
    def __new__(cls, name, bases, dic):
        dic['_vobj__migrations'] = []
        dic['_vobj__nested_defaults'] = {}
        ret = super().__new__(cls, name, bases, dic)

        for n, val in dic.items():
            ret._vobj__save_nested_default(n, val)

        return ret

    def __setattr__(cls, name, val):
        super().__setattr__(name, val)
        _ClassInfo.current_revision += 1
        cls._vobj__save_nested_default(name, val)

    def __delattr__(cls, name):
        super().__delattr__(name)
        _ClassInfo.current_revision += 1

    def __call__(cls, *args, **kwargs):
        ret = super().__call__(*args, **kwargs)

        # Not needed for other classes, since they are always created with the same values
        if isinstance(ret, cls) and cls.__init__ is not VersionedObject.__init__:
            ret.__dict__['_vobj__init_state'] = _InitState(args, kwargs, _snapshot(ret))

        return ret

    def _vobj__save_nested_default(cls, name, val):
        nested_defaults = cls.__dict__['_vobj__nested_defaults']
        nested_defaults.pop(name, None)

        if isinstance(type(val), type(cls)):
            nested_defaults[name] = _NestedDefault(val)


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
            if field.value == item:
                return True

        return False

    def __str__(self):
        try:
            attrs = _obj_to_dict(self)
        except Exception:
            # Failure in a user-defined to_dict method, this should not prevent printing the object
            return f"{self.__class__.__name__}(...)"

        try:
            json_str = json.dumps(attrs, default=repr)
        except (TypeError, ValueError, RecursionError):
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

        fields = {f.dot_name(): f.value for f in _walk_obj_attrs(self)}
        other_fields = {f.dot_name(): f.value for f in _walk_obj_attrs(other)}
        if fields.keys() != other_fields.keys():
            return False

        for n in fields:
            if fields[n] != other_fields[n]:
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
            obj, fieldname = self._vobj__find_field(name)
            if obj is None:
                raise InputValidationError(f"{self.__class__.__name__} object has no attribute '{name}'")

            value = initial_values[name]
            current_value = obj.__dict__[fieldname]

            if isinstance(current_value, VersionedObject) and value.__class__ is not current_value.__class__:
                raise InputValidationError(f"Value for '{name}' must be a {current_value.__class__.__name__} "
                                           f"instance, got {type(value).__name__}")

            setattr(obj, fieldname, _copy_value(value))

    def _vobj__find_field(self, name):
        """
        Find a field by its full dot name

        :return: tuple containing the object that directly contains the field, and the name of\
            the field in that object, or (None, None) if there is no such field
        """
        if not isinstance(name, str):
            return None, None

        obj = self
        *parents, fieldname = name.split('.')

        for n in parents:
            obj = obj.__dict__[n] if _is_instance_field(obj, n) else None
            if not isinstance(obj, VersionedObject):
                return None, None

        return (obj, fieldname) if _is_instance_field(obj, fieldname) else (None, None)

    def _vobj__populate_instance(self):
        info = _get_class_info(self.__class__)
        if info.defaults is None:
            info.defaults = [self._vobj__get_default(n, val) for n, val in _iter_class_fields(self.__class__)]

        if type(self).__setattr__ is object.__setattr__:
            attrs = self.__dict__
            for n, val, create in info.defaults:
                attrs[n] = val if create is None else create(val)
        else:
            for n, val, create in info.defaults:
                setattr(self, n, val if create is None else create(val))

    @classmethod
    def _vobj__get_default(cls, name, val):
        """
        :return: tuple containing the field name, default value, and a function that creates the\
            value for a new instance from the default value (None if it can be used directly)
        """
        if type(val) in _SIMPLE_TYPES:
            return name, val, None

        if isinstance(val, VersionedObject) or (inspect.isclass(val) and issubclass(val, VersionedObject)):
            return name, name, cls._vobj__create_nested

        if inspect.isclass(val) and issubclass(val, CustomValue):
            return name, val, lambda c: c()

        return name, val, _copy_default_value

    @classmethod
    def _vobj__create_nested(cls, name):
        """
        Create a new nested object with default values

        :param str name: name of the class attribute containing the nested object or class
        :return: new object instance, or None if the class attribute is not a nested object
        """
        for c in cls.__mro__:
            if name in c.__dict__:
                break
        else:
            return None

        val = c.__dict__[name]
        is_class = inspect.isclass(val) and issubclass(val, VersionedObject)
        if not is_class and not isinstance(val, VersionedObject):
            return None

        if hasattr(val, 'version'):
            obj_class = val if is_class else val.__class__
            raise InvalidVersionAttributeError(f"{obj_class.__name__} cannot have a version attribute. "
                                                "Only the top-level object can have a version attribute.")

        if is_class:
            return val()

        # Defaults are not saved for classes that don't inherit from VersionedObject
        nested_default = c.__dict__.get('_vobj__nested_defaults', {}).get(name)
        return (nested_default or _NestedDefault(val)).create()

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
        if type(old_version) in _SIMPLE_TYPES and old_version == version:
            return None, attrs

        current_version = old_version

        result = None

        if _normalize_version(old_version) != _normalize_version(version):
            result = MigrationResult(old_version, version, None, True)

            # Migration functions typically modify the dict they are given, so work
            # on a copy to avoid changing the caller's data
            attrs = _copy_value(dict(attrs))

            # Attempt migrations
            migrations = cls._vobj__all_migrations()
            for fromversion, toversion, migrate in _find_migration_path(migrations, old_version, version):
                attrs = migrate(attrs)
                if not isinstance(attrs, Mapping):
                    name = getattr(migrate, '__name__', repr(migrate))
                    raise TypeError(f"Migration function '{name}' ({fromversion} to {toversion}) must return "
                                    f"a dict, got {type(attrs).__name__}")

                current_version = toversion

            if _normalize_version(current_version) != _normalize_version(version):
                result.success = False

            result.version_reached = current_version

        return result, attrs

    def __getitem__(self, key):
        obj, fieldname = self._vobj__find_field(key)
        if obj is None:
            raise KeyError(f"{self.__class__.__name__} object has no attribute '{key}'")

        return obj.__dict__[fieldname]

    def __setitem__(self, key, value):
        obj, fieldname = self._vobj__find_field(key)
        if obj is None:
            raise KeyError(f"{self.__class__.__name__} object has no attribute '{key}'")

        setattr(obj, fieldname, value)

    def __iter__(self):
        for field in _walk_obj_attrs(self):
            yield field.dot_name()

_ObjField.set_obj_class(VersionedObject)


