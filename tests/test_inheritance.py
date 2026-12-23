import functools
from unittest import TestCase

from versionedobj import (VersionedObject, Serializer, ListField, InputValidationError,
                          InvalidVersionAttributeError, MigrationError, migration)


class TestInheritance(TestCase):
    def test_inherited_fields(self):
        """
        Tests that inherited fields, through multiple levels, behave like any other field
        """
        class Nested(VersionedObject):
            val = 1

        class Base(VersionedObject):
            version = "1"
            a = 1
            nested = Nested

        class Middle(Base):
            b = 2

        class Child(Middle):
            c = 3

        obj = Child(initial_values={"a": 10, "nested.val": 20})
        expected = {"version": "1", "a": 10, "nested": {"val": 20}, "b": 2, "c": 3}
        ser = Serializer(obj)

        self.assertEqual(expected, ser.to_dict())
        self.assertEqual(["version", "a", "b", "c", "nested.val"], list(obj))
        self.assertEqual(5, len(obj))

        loaded = Child()
        self.assertIsNone(ser.from_dict(expected, loaded))
        self.assertEqual(obj, loaded)

        ser.reset_to_defaults()
        self.assertEqual(Child(), obj)

        # Base classes are not affected
        self.assertEqual({"version": "1", "a": 1, "nested": {"val": 1}}, ser.to_dict(Base()))

    def test_missing_inherited_field_fails_validation(self):
        """
        Tests that inherited fields are required when validating
        """
        class Base(VersionedObject):
            a = 1

        class Child(Base):
            b = 2

        self.assertRaises(InputValidationError, Serializer(Child()).validate_dict, {"b": 2})

    def test_override_default(self):
        """
        Tests that a child class can override the default value of an inherited field
        """
        class Base(VersionedObject):
            a = 1
            b = 2

        class Child(Base):
            a = 100

        self.assertEqual({"a": 100, "b": 2}, Serializer(Child()).to_dict())
        self.assertEqual({"a": 1, "b": 2}, Serializer(Base()).to_dict())

    def test_inherited_mutable_defaults_not_shared(self):
        """
        Tests that mutable inherited defaults are not shared with the base class
        """
        class Base(VersionedObject):
            items = [1]

        class Child(Base):
            pass

        Child().items.append(2)
        self.assertEqual([1], Child().items)
        self.assertEqual([1], Base().items)

    def test_multiple_inheritance(self):
        """
        Tests that fields are combined from multiple base classes, that values are chosen
        by the normal python rules, and that attributes of other classes are not fields
        """
        class A(VersionedObject):
            a = 1
            shared = "A"

        class B(VersionedObject):
            b = 2
            shared = "B"

        class Mixin(object):
            not_a_field = 1

        class Child(Mixin, A, B):
            c = 3

        self.assertEqual({"a": 1, "b": 2, "c": 3, "shared": "A"}, Serializer(Child()).to_dict())

    def test_methods_and_properties_are_not_fields(self):
        """
        Tests that methods and properties, inherited or not, work and are not serialized
        """
        class Base(VersionedObject):
            a = 1

            def method(self):
                return self.a

            @property
            def prop(self):
                return self.a + 1

            @classmethod
            def class_method(cls):
                return cls.__name__

            @staticmethod
            def static_method():
                return "static"

            @functools.cached_property
            def cached(self):
                return self.a + 2

        class Child(Base):
            b = 2

            def method(self):
                return super().method() + 100

        for cls, method_result, data in [(Base, 1, {"a": 1}), (Child, 101, {"a": 1, "b": 2})]:
            obj = cls()
            ser = Serializer(obj)
            self.assertEqual(data, ser.to_dict())
            self.assertIsNone(ser.from_json(ser.to_json()))
            self.assertEqual(len(data), len(obj))
            self.assertEqual(obj, cls())
            self.assertEqual(hash(obj), hash(cls()))

            self.assertEqual(method_result, obj.method())
            self.assertEqual(2, obj.prop)
            self.assertEqual(cls.__name__, obj.class_method())
            self.assertEqual("static", obj.static_method())

            # Using a cached property stores the value on the instance, it is still not a field
            self.assertEqual(3, obj.cached)
            self.assertIn("cached", obj.__dict__)
            self.assertEqual(data, ser.to_dict())
            self.assertEqual(obj, cls())
            self.assertRaises(InputValidationError, ser.from_dict, {"cached": 9}, validate=False)

    def test_field_overridden_by_property(self):
        """
        Tests that an inherited field is removed if a child class replaces it with a property
        """
        class Base(VersionedObject):
            a = 1
            b = 2

        class Child(Base):
            @property
            def a(self):
                return self.b * 2

        obj = Child()
        self.assertEqual({"b": 2}, Serializer(obj).to_dict())
        self.assertEqual(4, obj.a)

    def test_nested_object_with_inherited_version(self):
        """
        Tests that a nested object cannot have a version, even if it is inherited
        """
        class Base(VersionedObject):
            version = "1"

        class Child(Base):
            a = 1

        class TestConfig(VersionedObject):
            nested = Child

        self.assertRaises(InvalidVersionAttributeError, TestConfig)

    def test_list_field_items(self):
        """
        Tests that inherited fields of ListField items are saved and loaded
        """
        class Base(VersionedObject):
            a = 1

        class Child(Base):
            b = 2

        class TestConfig(VersionedObject):
            items = ListField(Child)

        cfg = TestConfig()
        cfg.items.append(Child(initial_values={"a": 5}))
        data = Serializer(cfg).to_dict()
        self.assertEqual({"items": [{"a": 5, "b": 2}]}, data)

        loaded = TestConfig()
        Serializer(loaded).from_dict(data)
        self.assertEqual(cfg, loaded)

    def test_inherited_version_uses_base_migrations(self):
        """
        Tests that base class migrations are used if the version is inherited, and that
        migrations can be added to the child class without affecting the base class
        """
        class Base(VersionedObject):
            version = "2"
            new_name = 1

        class Child(Base):
            b = 2

        @migration(Base, "1", "2")
        def migrate_1_to_2(attrs):
            attrs["new_name"] = attrs.pop("old_name")
            return attrs

        @migration(Child, None, "2")
        def migrate_none_to_2(attrs):
            attrs["new_name"] = 50
            return attrs

        obj = Child()
        ser = Serializer(obj)
        self.assertTrue(ser.from_dict({"version": "1", "old_name": 5, "b": 6}).success)
        self.assertEqual({"version": "2", "new_name": 5, "b": 6}, ser.to_dict())

        # Data that was saved before inherited fields were supported
        self.assertTrue(ser.from_dict({"b": 7}).success)
        self.assertEqual({"version": "2", "new_name": 50, "b": 7}, ser.to_dict())

        self.assertRaises(MigrationError, ser.from_dict, {"new_name": 5}, Base())

    def test_own_version_ignores_base_migrations(self):
        """
        Tests that base class migrations are not used if the child class has its own version
        """
        class Base(VersionedObject):
            version = "2"
            a = 1

        class Child(Base):
            version = "2"

        @migration(Base, "1", "2")
        def migrate_1_to_2(attrs):
            self.fail("should not be called")

        self.assertRaises(MigrationError, Serializer(Child()).from_dict, {"version": "1", "a": 5})
