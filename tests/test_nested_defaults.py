from unittest import TestCase

from versionedobj import VersionedObject, Serializer, CustomValue, ListField


class TestNestedDefaults(TestCase):
    """
    Tests for nested object instances, with explicitly set values, in class attributes
    """
    def test_explicit_values_are_used(self):
        """
        Tests that explicitly set values are used, whichever way they were set, and that
        reset_to_defaults restores them
        """
        class Nested(VersionedObject):
            a = 1
            b = 2
            items = [0]

        nested = Nested(initial_values={"a": 10})
        nested.items.append(5)
        nested.added = 6

        class TestConfig(VersionedObject):
            nested1 = nested
            nested2 = Nested()

        expected = {"nested1": {"a": 10, "b": 2, "items": [0, 5], "added": 6},
                    "nested2": {"a": 1, "b": 2, "items": [0]}}

        cfg = TestConfig()
        ser = Serializer(cfg)
        self.assertEqual(expected, ser.to_dict())

        # Instances don't share anything with the class attribute, or each other
        cfg.nested1.a = 99
        cfg.nested1.items.append(99)
        self.assertEqual(expected, ser.to_dict(TestConfig()))
        self.assertEqual([0, 5], TestConfig.nested1.items)

        ser.reset_to_defaults()
        self.assertEqual(expected, ser.to_dict())

        # initial_values take priority
        cfg = TestConfig(initial_values={"nested1.a": 7})
        self.assertEqual(7, cfg.nested1.a)
        self.assertEqual([0, 5], cfg.nested1.items)

    def test_other_values_follow_class_defaults(self):
        """
        Tests that values which were not set explicitly use the current class defaults
        """
        class Nested(VersionedObject):
            a = 1
            b = 2

        class TestConfig(VersionedObject):
            nested = Nested(initial_values={"a": 10})

        Nested.a = 100
        Nested.b = 200
        self.assertEqual({"nested": {"a": 10, "b": 200}}, Serializer(TestConfig()).to_dict())

    def test_equal_value_with_different_type(self):
        """
        Tests that a value which is equal to the default, but has a different type, is used
        """
        class Nested(VersionedObject):
            a = 1

        class TestConfig(VersionedObject):
            nested = Nested(initial_values={"a": True})

        self.assertIs(True, TestConfig().nested.a)

    def test_multiple_levels(self):
        """
        Tests that explicitly set values are used at all nesting levels, and that values
        set in outer objects take priority
        """
        class Inner(VersionedObject):
            x = 1
            y = 2
            z = 3

        class Middle(VersionedObject):
            inner = Inner(initial_values={"x": 10, "y": 20})

        class Outer(VersionedObject):
            middle1 = Middle
            middle2 = Middle(initial_values={"inner.y": 200})
            middle3 = Middle(initial_values={"inner": Inner()})

        self.assertEqual({"middle1": {"inner": {"x": 10, "y": 20, "z": 3}},
                          "middle2": {"inner": {"x": 10, "y": 200, "z": 3}},
                          "middle3": {"inner": {"x": 1, "y": 2, "z": 3}}}, Serializer(Outer()).to_dict())

    def test_inheritance(self):
        """
        Tests that explicitly set values are inherited, and can be overridden
        """
        class Nested(VersionedObject):
            a = 1

        class Base(VersionedObject):
            nested1 = Nested(initial_values={"a": 10})
            nested2 = Nested(initial_values={"a": 20})
            nested3 = Nested(initial_values={"a": 30})

        class Child(Base):
            nested2 = Nested(initial_values={"a": 200})
            nested3 = Nested

        self.assertEqual({"nested1": {"a": 10}, "nested2": {"a": 200}, "nested3": {"a": 1}},
                         Serializer(Child()).to_dict())

    def test_class_attribute_assigned_later(self):
        """
        Tests that explicitly set values are updated when a class attribute is changed
        """
        class Nested(VersionedObject):
            a = 1

        class TestConfig(VersionedObject):
            nested = Nested(initial_values={"a": 10})

        TestConfig.nested = Nested(initial_values={"a": 20})
        self.assertEqual(20, TestConfig().nested.a)
        TestConfig.nested = Nested
        self.assertEqual(1, TestConfig().nested.a)
        TestConfig.nested = Nested()
        self.assertEqual(1, TestConfig().nested.a)

    def test_custom_and_list_values(self):
        """
        Tests that CustomValue and ListField values inside a nested instance are used
        """
        class Point(CustomValue):
            def __init__(self, x=0):
                self.x = x

            def to_dict(self):
                return self.x

            def from_dict(self, attrs):
                self.x = attrs

        class Item(VersionedObject):
            val = 0

        class Nested(VersionedObject):
            point = Point()
            items = ListField(Item)

        nested = Nested()
        nested.point.x = 5
        nested.items.append(Item(initial_values={"val": 7}))

        class TestConfig(VersionedObject):
            attr = nested

        expected = {"attr": {"point": 5, "items": [{"val": 7}]}}
        cfg = TestConfig()
        self.assertEqual(expected, Serializer(cfg).to_dict())
        cfg.attr.point.x = 9
        cfg.attr.items.clear()
        self.assertEqual(expected, Serializer(TestConfig()).to_dict())
