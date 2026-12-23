"""
Measures how long it takes to serialize and deserialize large objects of different shapes.

Usage: python tests/performance_tests/benchmark.py [path]

By default, the versionedobj package in this repository is measured. To compare with another
version, pass the path of a directory which contains the other 'versionedobj' package directory.
"""
import json
import os
import sys
import timeit

REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else REPO_DIR)

import versionedobj
from versionedobj import VersionedObject, ListField, Serializer

NUM_REPEATS = 5
MIN_SECONDS_PER_REPEAT = 0.1


def new_class(name, attrs):
    return type(VersionedObject)(name, (VersionedObject,), attrs)


def nested_object():
    obj_class = None
    for i in range(40):
        attrs = {f"field{n}": "value" for n in range(100)}
        if obj_class is not None:
            attrs["nested"] = obj_class

        obj_class = new_class(f"Nested{i}", attrs)

    return obj_class()


def list_field():
    item_class = new_class("Item", {"name": "value", "count": 1, "tags": ["a", "b"]})
    obj = new_class("ItemList", {"items": ListField(item_class)})()
    for _ in range(5000):
        obj.items.append(item_class())

    return obj


def plain_data():
    obj = new_class("PlainData", {"data": []})()
    obj.data = [{"x": i, "y": [i, i + 1]} for i in range(20000)]
    return obj


def measure(func):
    """
    Returns the time for a single call in milliseconds. The best result is used, since slower
    results are caused by other things running at the same time.
    """
    timer = timeit.Timer(func)
    number = 1
    while timer.timeit(number) < MIN_SECONDS_PER_REPEAT:
        number *= 2

    return min(timer.repeat(NUM_REPEATS, number)) / number * 1000


def main():
    print(f"versionedobj {versionedobj.__version__} ({os.path.dirname(versionedobj.__file__)})")
    print(f"Python {sys.version.split()[0]}, times are in milliseconds\n")

    columns = ("to_dict", "from_dict", "to_json", "from_json", "json.dumps", "json.loads")
    print(f"{'':<34}" + "".join(f"{c:>12}" for c in columns))

    for name, create in (("40 nested objects x 100 fields", nested_object),
                         ("ListField with 5000 items", list_field),
                         ("Plain list with 20000 dicts", plain_data)):
        obj = create()
        ser = Serializer(obj)
        attrs = ser.to_dict()
        jsonstr = json.dumps(attrs)

        funcs = (ser.to_dict, lambda: ser.from_dict(attrs), ser.to_json, lambda: ser.from_json(jsonstr),
                 lambda: json.dumps(attrs), lambda: json.loads(jsonstr))
        print(f"{name:<34}" + "".join(f"{measure(f):>12.2f}" for f in funcs))


if __name__ == "__main__":
    main()
