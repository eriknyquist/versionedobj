from unittest import TestCase

from versionedobj import (VersionedObject, Serializer, ListField, CustomValue, InputValidationError,
                          LoadObjectError, migration)


class Item(VersionedObject):
    val = 0


class Group(VersionedObject):
    name = "x"
    items = ListField(Item)


class Nested(VersionedObject):
    items = ListField(Item)


class ListConfig(VersionedObject):
    a = 1
    items = ListField(Item)
    groups = ListField(Group)
    nested = Nested
    b = 2


def _data(**kwargs):
    data = {
        "a": 10,
        "items": [{"val": 1}, {"val": 2}],
        "groups": [{"name": "g", "items": [{"val": 3}]}],
        "nested": {"items": [{"val": 4}]},
        "b": 20
    }
    data.update(kwargs)
    return data


class TestListValidation(TestCase):
    def test_valid_data(self):
        """
        Tests that valid data passes validation and is loaded, and that validation does not
        change the object
        """
        cfg = ListConfig()
        ser = Serializer(cfg)
        ser.validate_dict(_data())
        self.assertEqual(ListConfig(), cfg)

        items = cfg.items
        self.assertIsNone(ser.from_dict(_data()))
        self.assertEqual(_data(), ser.to_dict())
        self.assertIs(items, cfg.items)

    def test_invalid_items(self):
        """
        Tests that invalid list items fail validation, and that the object is not changed
        when trying to load them, with or without validation
        """
        bad_lists = [
            [{"val": 1}, {"bogus": 1}],
            [{"val": 1}, {}],
            [{"val": 1}, {"val": 1, "bogus": 1}],
            [{"val": 1}, 5],
            [{"val": 1}, None],
            ["val"],
            5, None, "", "abc", {}, {"val": 1},
        ]

        for bad in bad_lists:
            for data in (_data(items=bad), _data(nested={"items": bad}),
                         _data(groups=[{"name": "g", "items": bad}])):
                cfg = ListConfig(initial_values={"a": 5})
                cfg.items.append(Item(initial_values={"val": 7}))
                ser = Serializer(cfg)
                before = ser.to_dict()

                self.assertRaises(InputValidationError, ser.validate_dict, data)
                self.assertRaises(InputValidationError, ser.from_dict, data)
                self.assertRaises(InputValidationError, ser.from_dict, data, validate=False)
                self.assertEqual(before, ser.to_dict())

    def test_error_message_has_item_index(self):
        """
        Tests that the error message identifies which list item is invalid
        """
        data = _data(groups=[{"name": "g", "items": [{"val": 1}, {"bogus": 1}]}])
        with self.assertRaises(InputValidationError) as cm:
            Serializer(ListConfig()).validate_dict(data)

        self.assertEqual("Invalid Group item at list index 0: Invalid Item item at list index 1: "
                         "Unrecognized attribute name 'bogus' in dict", str(cm.exception))

    def test_filtered_lists_are_not_validated(self):
        """
        Tests that invalid list items are ignored if the list is filtered out
        """
        cfg = ListConfig()
        ser = Serializer(cfg)
        data = _data(items=[{"bogus": 1}])

        for filters in ({"ignore": ["items"]}, {"only": ["a"]}):
            ser.validate_dict(data, **filters)
            ser.from_dict(data, **filters)
            self.assertEqual(10, cfg.a)
            self.assertEqual(0, len(cfg.items))

    def test_item_migrations(self):
        """
        Tests that list items are migrated before validation, that migrations are only
        performed once when loading, and that items which cannot be migrated are invalid
        """
        class VersionedItem(VersionedObject):
            version = "2"
            new = 0

        class TestConfig(VersionedObject):
            a = 1
            items = ListField(VersionedItem)

        calls = []

        @migration(VersionedItem, "1", "2")
        def migrate_1_to_2(attrs):
            calls.append(1)
            attrs["new"] = attrs.pop("old")
            return attrs

        cfg = TestConfig()
        ser = Serializer(cfg)
        data = {"a": 5, "items": [{"version": "1", "old": 6}]}

        ser.validate_dict(data)
        self.assertEqual({"a": 5, "items": [{"version": "1", "old": 6}]}, data)

        calls.clear()
        ser.from_dict(data)
        self.assertEqual(1, len(calls))
        self.assertEqual({"a": 5, "items": [{"version": "2", "new": 6}]}, ser.to_dict())

        bad = {"a": 9, "items": [{"version": "0", "old": 6}]}
        self.assertRaises(InputValidationError, ser.validate_dict, bad)
        self.assertRaises(LoadObjectError, ser.from_dict, bad)
        self.assertEqual({"a": 5, "items": [{"version": "2", "new": 6}]}, ser.to_dict())

    def test_custom_value_failure(self):
        """
        Tests that no other fields are changed when a user-defined from_dict method fails
        """
        class BadValue(CustomValue):
            def to_dict(self):
                return 0

            def from_dict(self, attrs):
                raise RuntimeError()

        class TestConfig(VersionedObject):
            a = 1
            items = ListField(Item)
            bad = BadValue()

        cfg = TestConfig()
        ser = Serializer(cfg)
        self.assertRaises(RuntimeError, ser.from_dict, {"a": 5, "items": [{"val": 1}], "bad": 0})
        self.assertEqual({"a": 1, "items": [], "bad": 0}, ser.to_dict())

    def test_list_field_subclass_from_dict(self):
        """
        Tests that a from_dict method defined by a ListField subclass is still used
        """
        class ReversedList(ListField):
            def from_dict(self, attrs):
                super().from_dict(list(reversed(attrs)))

        class TestConfig(VersionedObject):
            items = ReversedList(Item)

        cfg = TestConfig()
        Serializer(cfg).from_dict({"items": [{"val": 1}, {"val": 2}]})
        self.assertEqual([2, 1], [i.val for i in cfg.items])
