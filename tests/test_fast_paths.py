import json
from unittest import TestCase, mock

from versionedobj import (VersionedObject, Serializer, ListField, CustomValue, migration,
                          LoadObjectError, InputValidationError)


class Upper(CustomValue):
    def __init__(self, value="a"):
        self.value = value

    def to_dict(self):
        return self.value.upper()

    def from_dict(self, attrs):
        self.value = attrs.lower()


class Item(VersionedObject):
    name = "item"
    tags = ["a"]


class OnlyNested(VersionedObject):
    item = Item


class Config(VersionedObject):
    version = "1"
    first = OnlyNested
    a = 1
    items = ListField(Item)
    second = Item(initial_values={"name": "second"})
    custom = Upper()
    data = {"x": [1]}


def _config():
    cfg = Config()
    cfg.a = None
    cfg.items.append(Item(initial_values={"tags": [1, [2]]}))
    cfg.first.item.name = "new"
    cfg.custom.value = "b"
    return cfg


def _load_result(attrs, validate):
    cfg = Config()
    try:
        Serializer(cfg).from_dict(attrs, validate=validate)
        error = None
    except (InputValidationError, LoadObjectError) as e:
        error = type(e), str(e)

    return error, Serializer(cfg).to_json()


class TestFastPaths(TestCase):
    """
    Tests that the faster methods used without filters have the same results as the general methods
    """
    def test_saving(self):
        cfg = _config()
        ser = Serializer(cfg)
        fast = ser.to_dict(), ser.to_json()
        self.assertEqual("item", fast[0]["items"][0]["name"])

        # Causes the general method to be used
        with mock.patch("versionedobj.utils._nested_to_dict", side_effect=RecursionError()):
            self.assertEqual(fast, (ser.to_dict(), ser.to_json()))

        # Order of names must also be the same
        self.assertEqual(["version", "a", "items", "custom", "data", "second", "first"], list(fast[0]))
        self.assertEqual(json.dumps(fast[0]), fast[1])

    def test_loading(self):
        good = Serializer(_config()).to_dict()

        def changed(*path, value=None, remove=False):
            attrs = json.loads(json.dumps(good))
            d = attrs
            for n in path[:-1]:
                d = d[n]

            if remove:
                del d[path[-1]]
            else:
                d[path[-1]] = value

            return attrs

        test_data = [
            good,
            changed("a", remove=True),
            changed("version", remove=True),
            changed("typo", value=1),
            changed("__class__", value=1),
            changed(5, value=1),
            changed("first", value=None),
            changed("first", value=5),
            changed("first", "item", value=[]),
            changed("first", "item", "name", remove=True),
            changed("first", "item", "typo", value=1),
            changed("first", "item", "version", value=1),
            changed("items", value=5),
            changed("items", 0, value=5),
            changed("items", 0, "typo", value=1),
            changed("a", value={"b": 1}),
            changed("data", value=None),
        ]

        num_errors = 0
        for attrs in test_data:
            for validate in (True, False):
                fast = _load_result(attrs, validate)
                with mock.patch.object(Serializer, "_plan_load_unfiltered", return_value=None):
                    self.assertEqual(_load_result(attrs, validate), fast)

                num_errors += fast[0] is not None

        self.assertGreater(num_errors, 10)

    def test_no_shared_values(self):
        """
        Tests that values are still copied wherever something else could be using them
        """
        cfg = _config()
        ser = Serializer(cfg)
        attrs = ser.to_dict()
        attrs["data"]["x"].append(2)
        attrs["items"][0]["tags"].append(2)
        attrs["second"]["tags"].append(2)
        self.assertEqual(_config(), cfg)

        attrs = ser.to_dict()
        ser.from_dict(attrs)
        cfg.data["x"].append(2)
        cfg.items[0].tags.append(2)
        self.assertEqual(Serializer(_config()).to_dict(), attrs)
        self.assertEqual({"x": [1]}, Config().data)

    def test_migration_values_are_copied(self):
        class Migrated(VersionedObject):
            version = "2"
            data = []

        shared = [1]

        @migration(Migrated, "1", "2")
        def migrate(attrs):
            attrs["data"] = shared
            return attrs

        cfg = Migrated()
        Serializer(cfg).from_json('{"version": "1"}')
        cfg.data.append(2)
        self.assertEqual([1], shared)

    def test_subclass_methods_are_used(self):
        class UpperSerializer(Serializer):
            def to_dict(self, *args, **kwargs):
                return {n.upper(): v for n, v in super().to_dict(*args, **kwargs).items()}

            def from_dict(self, attrs, *args, **kwargs):
                return super().from_dict({n.lower(): v for n, v in attrs.items()}, *args, **kwargs)

        class NameList(ListField):
            def to_dict(self):
                return [i.name for i in self]

        class TestConfig(VersionedObject):
            a = 1
            names = NameList(Item)

        cfg = TestConfig()
        cfg.names.append(Item())
        self.assertEqual({"a": 1, "names": ["item"]}, Serializer(cfg).to_dict())

        item = Item()
        ser = UpperSerializer(item)
        self.assertEqual('{"NAME": "item", "TAGS": ["a"]}', ser.to_json())
        ser.from_json('{"NAME": "x", "TAGS": []}')
        self.assertEqual("x", item.name)

    def test_custom_setattr(self):
        names = []

        class TestConfig(VersionedObject):
            a = 1

            def __setattr__(self, name, value):
                names.append(name)
                super().__setattr__(name, value)

        cfg = TestConfig()
        Serializer(cfg).from_dict({"a": 2})
        self.assertEqual(["a", "a"], names)

    def test_many_levels(self):
        """
        Tests an object with more nesting levels than the recursion limit
        """
        class Node(VersionedObject):
            val = 1
            next = None

        first = node = Node()
        for _ in range(3000):
            node.next = Node()
            node = node.next

        attrs = Serializer(first).to_dict(first)
        for _ in range(3000):
            attrs = attrs["next"]

        self.assertEqual({"val": 1, "next": None}, attrs)


class TestClassChanges(TestCase):
    """
    Tests that changing a class is noticed, after information about the class was saved
    """
    def test_changed_defaults(self):
        class Base(VersionedObject):
            a = 1

        class Child(Base):
            b = [1]

        class Parent(VersionedObject):
            child = Child()

        def values():
            return Serializer(Parent()).to_dict()["child"]

        self.assertEqual({"a": 1, "b": [1]}, values())
        Base.a = 2
        self.assertEqual({"a": 2, "b": [1]}, values())
        Child.b.append(2)
        self.assertEqual({"a": 2, "b": [1, 2]}, values())
        Child.b = 5
        self.assertEqual({"a": 2, "b": 5}, values())
        Base.c = Item
        self.assertEqual({"a": 2, "b": 5, "c": {"name": "item", "tags": ["a"]}}, values())
        del Base.c
        del Child.b
        self.assertEqual({"a": 2}, values())

    def test_field_replaced_with_property(self):
        class Mixin:
            pass

        class TestConfig(Mixin, VersionedObject):
            a = 1

        for cls in (TestConfig, Mixin):
            cfg = TestConfig()
            cfg.b = 2
            self.assertEqual({"a": 1, "b": 2}, Serializer(cfg).to_dict())
            cls.b = property(lambda self: 5)
            self.assertEqual({"a": 1}, Serializer(cfg).to_dict())
            del cls.b
            self.assertEqual({"a": 1, "b": 2}, Serializer(cfg).to_dict())


class TestClassDefinition(TestCase):
    def test_nested_instances_are_not_compared(self):
        """
        Tests that whole nested objects are not compared when a class is defined, since this is
        very slow if there are a lot of nesting levels
        """
        with mock.patch.object(VersionedObject, "__eq__", side_effect=AssertionError()) as mock_eq:
            nested = Item(initial_values={"name": "x"})
            for _ in range(5):
                class Level(VersionedObject):
                    child = nested

                nested = Level()

        self.assertEqual(0, mock_eq.call_count)
        self.assertEqual("x", Level().child.child.child.child.child.name)
