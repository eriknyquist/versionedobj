import copy
import ctypes
import itertools
import json
import os
import pickle
import stat
import sys
import tempfile
import types
from unittest import TestCase, mock, skipIf

import versionedobj
from versionedobj import (VersionedObject, Serializer, FileLoader, ListField, CustomValue, migration,
                          LoadObjectError, MigrationError, InvalidFilterError, InputValidationError)


class Nested(VersionedObject):
    val = 1
    other = 2


class Config(VersionedObject):
    a = 1
    nested = Nested


class Point(CustomValue):
    def __init__(self, x=0):
        self.x = x

    def to_dict(self):
        return self.x

    def from_dict(self, attrs):
        if attrs == "bad":
            self.x = "partial"
            raise RuntimeError()

        self.x = attrs


class ArrayLike(object):
    """
    Behaves like a numpy array, comparing two arrays does not return a bool
    """
    def __eq__(self, other):
        return ArrayLike()

    def __ne__(self, other):
        return ArrayLike()

    def __bool__(self):
        raise ValueError("The truth value of an array is ambiguous")


class PickleConfig(VersionedObject):
    a = 1

    def __init__(self, func=None):
        super().__init__()
        self.a = 2


class TestNestedInit(TestCase):
    """
    Tests for nested default instances of classes with a user-defined __init__ method
    """
    def _id_class(self):
        counter = itertools.count(1)

        class WithId(VersionedObject):
            id = 0
            tags = []
            val = 1
            items = []

            def __init__(self, val=1, initial_values={}):
                super().__init__(initial_values)
                self.id = next(counter)
                self.tags = [self.id]
                self.val = val

        return WithId

    def test_generated_values_are_not_frozen(self):
        WithId = self._id_class()

        class Middle(VersionedObject):
            obj = WithId()

        class TestConfig(VersionedObject):
            nested = WithId()
            middle = Middle()

        objs = [TestConfig() for _ in range(3)]
        ids = [o.nested.id for o in objs] + [o.middle.obj.id for o in objs]
        self.assertEqual(6, len(set(ids)))
        for o in objs:
            self.assertEqual([o.nested.id], o.nested.tags)

    def test_explicit_values_are_kept(self):
        WithId = self._id_class()
        nested = WithId(5, initial_values={"items": [1]})
        nested.items.append(2)
        assigned = WithId(val=6)
        assigned.id = "explicit"

        class TestConfig(VersionedObject):
            nested1 = nested
            nested2 = assigned

        obj1, obj2 = TestConfig(), TestConfig()
        for obj in (obj1, obj2):
            self.assertEqual(5, obj.nested1.val)
            self.assertEqual([1, 2], obj.nested1.items)
            self.assertEqual(6, obj.nested2.val)
            self.assertEqual("explicit", obj.nested2.id)

        self.assertNotEqual(obj1.nested1.id, obj2.nested1.id)
        obj1.nested1.items.append(3)
        self.assertEqual([1, 2], obj2.nested1.items)

    def test_required_arguments(self):
        class Required(VersionedObject):
            val = 0

            def __init__(self, val):
                super().__init__()
                self.val = val

        class TestConfig(VersionedObject):
            nested = Required(5)

        self.assertEqual(5, TestConfig().nested.val)

    def test_nested_object_changed_by_init(self):
        counter = itertools.count(1)

        class Middle(VersionedObject):
            inner = Nested

            def __init__(self):
                super().__init__()
                self.inner.val = next(counter)

        default = Middle()
        default.inner.other = 20

        class TestConfig(VersionedObject):
            middle = default

        objs = [TestConfig() for _ in range(3)]
        self.assertEqual(3, len(set(o.middle.inner.val for o in objs)))
        self.assertEqual([20, 20, 20], [o.middle.inner.other for o in objs])

    def test_array_values(self):
        class WithArray(VersionedObject):
            arr = ArrayLike()

        class TestConfig(VersionedObject):
            nested = WithArray()

        self.assertIsInstance(TestConfig().nested.arr, ArrayLike)

    def test_mixin_default(self):
        class Mixin(object):
            nested = Nested(initial_values={"val": 5})

        class TestConfig(Mixin, Config):
            pass

        self.assertEqual(5, TestConfig().nested.val)

    def test_copy_and_pickle(self):
        """
        Tests that constructor arguments are not included when an object is copied or pickled
        """
        obj = PickleConfig(func=lambda: None)
        for new_obj in (copy.copy(obj), copy.deepcopy(obj), pickle.loads(pickle.dumps(obj))):
            self.assertEqual(obj, new_obj)
            self.assertEqual({"a": 2}, Serializer(new_obj).to_dict())


class TestVersions(TestCase):
    def test_tuple_version(self):
        class TestConfig(VersionedObject):
            version = (1, (2, 0))
            val = 1

        @migration(TestConfig, (1, (1, 0)), (1, (2, 0)))
        def migrate(attrs):
            return attrs

        cfg = TestConfig(initial_values={"val": 5})
        jsonstr = Serializer(cfg).to_json()
        loaded = TestConfig()
        self.assertIsNone(Serializer(loaded).from_json(jsonstr))
        self.assertEqual(cfg, loaded)

        self.assertTrue(Serializer(loaded).from_json('{"version": [1, [1, 0]], "val": 6}').success)
        self.assertEqual(6, loaded.val)
        self.assertRaises(MigrationError, Serializer(loaded).from_json, '{"version": [1, [0, 0]], "val": 6}')

    def test_validate_dict_migrates(self):
        class TestConfig(VersionedObject):
            version = "2"
            new = 1

        @migration(TestConfig, "1", "2")
        def migrate(attrs):
            attrs["new"] = attrs.pop("old")
            return attrs

        cfg = TestConfig()
        ser = Serializer(cfg)
        data = {"version": "1", "old": 5}
        ser.validate_dict(data)
        self.assertEqual({"version": "1", "old": 5}, data)
        self.assertEqual(1, cfg.new)
        ser.validate_dict({"version": "2", "new": 5})

        for bad in ({"version": "0", "new": 5}, {"new": 5}, {"version": "2", "old": 5}):
            self.assertRaises(InputValidationError, ser.validate_dict, bad)

        # Other types of dicts can also be migrated
        ser.from_dict(types.MappingProxyType(data))
        self.assertEqual(5, cfg.new)

    def test_migration_without_return(self):
        class TestConfig(VersionedObject):
            version = "2"
            val = 1

        @migration(TestConfig, "1", "2")
        def bad_migration(attrs):
            attrs["val"] = 5

        cfg = TestConfig()
        with self.assertRaises(TypeError) as cm:
            Serializer(cfg).from_dict({"version": "1", "val": 1})

        self.assertEqual("Migration function 'bad_migration' (1 to 2) must return a dict, got NoneType",
                         str(cm.exception))
        self.assertEqual(1, cfg.val)


class TestSerializerObject(TestCase):
    def test_invalid_objects(self):
        """
        Tests that classes and other values are rejected, and that class defaults are not changed
        """
        for bad in (Config, 5, {"a": 1}):
            self.assertRaises(ValueError, Serializer, bad)

        for bad in (Config, 5, None):
            ser = Serializer()
            self.assertRaises(ValueError, ser.to_dict, bad)
            self.assertRaises(ValueError, ser.to_json, bad)
            self.assertRaises(ValueError, ser.validate_dict, {}, bad)
            self.assertRaises(ValueError, ser.from_dict, {"a": 5}, bad, validate=False)
            self.assertRaises(ValueError, ser.reset_to_defaults, bad)

        self.assertEqual(1, Config.a)


class TestOptionalNestedObjects(TestCase):
    def test_round_trip(self):
        cfg = Config()
        cfg.nested = None
        ser = Serializer(cfg)
        jsonstr = ser.to_json()
        self.assertEqual('{"a": 1, "nested": null}', jsonstr)

        for obj in (Config(), cfg):
            for validate in (True, False):
                ser.from_json(jsonstr, obj, validate=validate)
                self.assertIsNone(obj.nested)

    def test_nested_object_is_created(self):
        class Inner(VersionedObject):
            x = 1
            point = Point()
            points = ListField(Nested)

        class Middle(VersionedObject):
            inner = Inner(initial_values={"x": 2})
            y = 3

        class TestConfig(VersionedObject):
            middle = Middle

        data = {"middle": {"y": 30, "inner": {"x": 20, "point": 5, "points": [{"val": 6, "other": 7}]}}}
        for validate in (True, False):
            for remove_inner in (True, False):
                cfg = TestConfig()
                if remove_inner:
                    cfg.middle.inner = None
                else:
                    cfg.middle = None

                ser = Serializer(cfg)
                if validate:
                    ser.validate_dict(data)

                ser.from_dict(data, validate=validate)
                self.assertIsInstance(cfg.middle.inner, Inner)
                self.assertEqual(data, ser.to_dict())

        # Partial data, the rest should have default values
        cfg = TestConfig()
        cfg.middle = None
        ser = Serializer(cfg)
        self.assertRaises(InputValidationError, ser.from_dict, {"middle": {"y": 30}})
        self.assertRaises(InputValidationError, ser.from_dict, {"middle": {"y": 30, "bad": 1}}, validate=False)
        self.assertIsNone(cfg.middle)
        ser.from_dict({"middle": {"y": 30}}, validate=False)
        self.assertEqual((30, 2), (cfg.middle.y, cfg.middle.inner.x))

    def test_filters(self):
        data = {"a": 5, "nested": {"val": 6, "other": 7}}
        for filters, a, nested in [({"only": ["a"]}, 5, None), ({"ignore": ["nested"]}, 5, None),
                                   ({"only": ["nested.val"]}, 1, {"val": 6, "other": 2}),
                                   ({"ignore": ["nested.val"]}, 5, {"val": 1, "other": 7})]:
            cfg = Config()
            cfg.nested = None
            ser = Serializer(cfg)
            ser.validate_dict(data, **filters)
            ser.from_dict(data, **filters)
            self.assertEqual({"a": a, "nested": nested}, ser.to_dict())

            # Filters for fields inside the object can still be used if it is None
            cfg.nested = None
            ser.to_dict(**filters)

        # An ignored value should not be removed by loading null
        cfg = Config()
        self.assertRaises(InputValidationError, Serializer(cfg).from_dict, {"a": 1, "nested": None},
                          ignore=["nested.val"])
        self.assertEqual(Config(), cfg)
        Serializer(cfg).from_dict({"a": 5, "nested": None}, ignore=["nested"])
        self.assertEqual(1, cfg.nested.val)


class TestFilterChecks(TestCase):
    def test_strings(self):
        cfg = Config()
        ser = Serializer(cfg)
        for name in ("only", "ignore"):
            for func in (ser.to_dict, ser.to_json, lambda **kw: ser.from_dict({"a": 5}, **kw),
                         lambda **kw: ser.validate_dict({"a": 5}, **kw)):
                self.assertRaises(InvalidFilterError, func, **{name: "a"})

        self.assertEqual(1, cfg.a)

    def test_unknown_names_when_saving(self):
        ser = Serializer(Config())
        for bad in ("typo", "nested.typo", "nested.", "a.b", "nested.val.x", "", "__dict__"):
            self.assertRaises(InvalidFilterError, ser.to_dict, only=["a", bad])
            self.assertRaises(InvalidFilterError, ser.to_dict, ignore=["a", bad])

        self.assertEqual({"a": 1}, ser.to_dict(only=("a",)))
        self.assertEqual({"a": 1}, ser.to_dict(ignore={"nested"}))


class TestFiles(TestCase):
    def setUp(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.dir = tempdir.name
        self.filename = os.path.join(self.dir, "test_file.json")

    def _read(self, filename=None):
        with open(filename or self.filename, 'rb') as fh:
            return fh.read()

    def _write(self, data):
        with open(self.filename, 'wb') as fh:
            fh.write(data)

    def test_failure_while_writing(self):
        """
        Tests that the original file is not changed, and that no other files are left behind,
        if saving is interrupted
        """
        cfg = Config()
        ser = Serializer(cfg)
        ser.to_file(self.filename)
        saved = self._read()
        cfg.a = 5

        for name, exc in [("os.fsync", OSError("disk full")), ("os.fsync", KeyboardInterrupt()),
                          ("os.replace", OSError("failed"))]:
            with mock.patch(name, side_effect=exc):
                self.assertRaises(type(exc), ser.to_file, self.filename)

            self.assertEqual(saved, self._read())
            self.assertEqual(["test_file.json"], os.listdir(self.dir))

        ser.to_file(self.filename)
        self.assertEqual(5, json.loads(self._read())["a"])
        self.assertEqual(["test_file.json"], os.listdir(self.dir))

    def test_direct_write_fallback(self):
        """
        Tests that the file is still saved if it can't be replaced with a new file
        """
        cfg = Config()
        ser = Serializer(cfg)
        ser.to_file(self.filename)
        for i, name in enumerate(("os.replace", "shutil.copymode")):
            cfg.a = i + 10
            with mock.patch(name, side_effect=PermissionError()):
                ser.to_file(self.filename)

            self.assertEqual(cfg.a, json.loads(self._read())["a"])
            self.assertEqual(["test_file.json"], os.listdir(self.dir))

    @skipIf(sys.platform == "win32", "requires POSIX file permissions and links")
    def test_permissions_and_links(self):
        cfg = Config()
        ser = Serializer(cfg)

        old_umask = os.umask(0o027)
        try:
            ser.to_file(self.filename)
        finally:
            os.umask(old_umask)

        self.assertEqual(0o640, stat.S_IMODE(os.stat(self.filename).st_mode))
        os.chmod(self.filename, 0o604)
        symlink, hardlink = os.path.join(self.dir, "symlink"), os.path.join(self.dir, "hardlink")
        os.symlink("test_file.json", symlink)

        cfg.a = 5
        ser.to_file(symlink)
        self.assertTrue(os.path.islink(symlink))
        self.assertEqual(5, json.loads(self._read())["a"])
        self.assertEqual(0o604, stat.S_IMODE(os.stat(self.filename).st_mode))

        os.link(self.filename, hardlink)
        cfg.a = 6
        ser.to_file(self.filename)
        self.assertEqual(self._read(), self._read(hardlink))

        # Special files, and other types of file names
        ser.to_file(os.devnull)
        self.assertTrue(os.path.exists(os.devnull) and not os.path.isfile(os.devnull))
        cfg.a = 7
        ser.to_file(os.fsencode(self.filename))
        self.assertEqual(7, json.loads(self._read())["a"])

    def test_encoding(self):
        ser = Serializer(Config())
        for prefix in (b"", b"\xef\xbb\xbf"):
            self._write(prefix + '{"a": "\u00e9\u4e2d", "nested": null}'.encode("utf-8"))
            ser.from_file(self.filename)
            self.assertEqual("\u00e9\u4e2d", ser.obj.a)

        self._write(b'{"a": "\xff\xfe"}')
        self.assertRaises(LoadObjectError, ser.from_file, self.filename)
        self.assertRaises(LoadObjectError, ser.from_json, b'{"a": "\xff\xfe"}')

    def test_json_errors(self):
        ser = Serializer(Config())
        with self.assertRaises(LoadObjectError) as cm:
            ser.from_json('{"a": 1,\n "b" 2}')

        self.assertIn("line 2", str(cm.exception))
        self.assertRaises(LoadObjectError, ser.from_json, '{"a": ' + '[' * 200000 + ']' * 200000 + '}')

    def test_file_loader_indent(self):
        for indent in (None, 4):
            with FileLoader(Config, self.filename, indent=indent) as obj:
                pass

            self.assertEqual(Serializer(obj).to_json(indent=indent).encode(), self._read())


class TestCustomValues(TestCase):
    def test_failed_load_is_undone(self):
        class TestConfig(VersionedObject):
            a = 1
            p1 = Point(1)
            p2 = Point(2)
            p3 = Point(3)

        cfg = TestConfig()
        ser = Serializer(cfg)
        self.assertRaises(RuntimeError, ser.from_dict, {"a": 5, "p1": 10, "p2": "bad", "p3": 30})
        self.assertEqual({"a": 1, "p1": 1, "p2": 2, "p3": 3}, ser.to_dict())

        p1 = cfg.p1
        ser.from_dict({"a": 5, "p1": 10, "p2": 20, "p3": 30})
        self.assertEqual({"a": 5, "p1": 10, "p2": 20, "p3": 30}, ser.to_dict())
        self.assertIs(p1, cfg.p1)

    def test_equality(self):
        class OtherPoint(Point):
            pass

        class TestConfig(VersionedObject):
            point = Point()

        cfg1, cfg2 = TestConfig(), TestConfig()
        self.assertEqual(cfg1, cfg2)
        self.assertEqual(hash(cfg1), hash(cfg2))
        cfg2.point.x = 5
        self.assertNotEqual(cfg1, cfg2)

        self.assertEqual(Point([1]), Point([1]))
        self.assertEqual(1, len({Point([1]), Point([1])}))
        self.assertNotEqual(Point(1), OtherPoint(1))
        self.assertNotEqual(Point(1), 1)

        # to_dict is not implemented
        val = CustomValue()
        self.assertEqual(val, val)
        self.assertNotEqual(val, CustomValue())
        self.assertEqual(2, len({val, CustomValue()}))

    def test_class_as_default(self):
        class TestConfig(VersionedObject):
            point = Point

        cfg = TestConfig()
        cfg.point.x = 5
        self.assertEqual({"point": 5}, Serializer(cfg).to_dict())
        self.assertEqual({"point": 0}, Serializer(TestConfig()).to_dict())

    def test_repr(self):
        class TestConfig(VersionedObject):
            val = CustomValue()

        self.assertEqual("TestConfig(...)", repr(TestConfig()))


class TestMisc(TestCase):
    def test_list_field_copies(self):
        class SubList(ListField):
            pass

        for cls in (ListField, SubList):
            x = cls([Nested()])
            x.extra = 5
            for y in (copy.copy(x), x.copy(), x[:], x + [], [] + x):
                self.assertIs(cls, type(y))
                self.assertEqual(5, y.extra)
                y.append(Nested())
                self.assertEqual((1, 2), (len(x), len(y)))

    def test_uncopyable_values(self):
        class TestConfig(VersionedObject):
            val = ctypes.pointer(ctypes.c_int(1))

        cfg = TestConfig()
        self.assertIs(TestConfig.val, cfg.val)

        circular = [1]
        circular.append(circular)
        deep = []
        for _ in range(100000):
            deep = [deep]

        ser = Serializer(cfg)
        ser.from_dict({"val": circular})
        self.assertIsNot(circular, cfg.val)
        saved = ser.to_dict()["val"]
        self.assertIs(saved, saved[1])
        self.assertIsNot(saved, cfg.val)

        ser.from_dict({"val": deep})
        ser.to_dict()

        # Deleting this normally is recursive, which can crash some python versions
        cfg.val = None
        while deep:
            deep = deep.pop()

    def test_equality_after_deleting_attribute(self):
        cfg1, cfg2 = Config(), Config()
        del cfg1.a
        self.assertFalse(cfg1 == cfg2)
        self.assertFalse(cfg2 == cfg1)

    def test_keys_are_limited_to_fields(self):
        class TestConfig(Config):
            def method(self):
                pass

        cfg = TestConfig()
        nested = Nested(initial_values={"val": 5})
        cfg["nested"] = nested
        self.assertIs(nested, cfg["nested"])
        self.assertEqual(5, cfg["nested.val"])

        for key in ("__class__", "__dict__", "method", "a.real", "nested.__dict__", "_vobj__migrations", 5, None):
            self.assertRaises(KeyError, lambda: cfg[key])
            self.assertRaises(KeyError, cfg.__setitem__, key, Nested)

        self.assertIs(TestConfig, type(cfg))

    def test_star_import(self):
        names = {}
        exec("from versionedobj import *", names)
        names.pop("__builtins__")
        self.assertEqual(set(versionedobj.__all__), set(names))
        self.assertIn("add_migration", names)
        self.assertFalse(any(isinstance(v, types.ModuleType) for v in names.values()))
