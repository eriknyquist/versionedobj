import gc
import importlib
import statistics
import time
import string
import random
import sys
import os
import tempfile

import matplotlib
import matplotlib.pyplot as plt

# Use the versionedobj package in this repository, even if another version is installed
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from versionedobj import Serializer


def gen_random_string():
    return ''.join(random.choices(string.ascii_letters + string.digits, k=random.randrange(64, 96)))

def generate_big_class(filename, nesting_levels=100, vars_per_level=1000):
    with open(filename, 'w') as fh:
        fh.write("from versionedobj import VersionedObject\n\n")

        # First, generate all the nested classes...
        for n in range(nesting_levels):
            fh.write(f"class NestedConfig{n}(VersionedObject):\n")

            for v in range(vars_per_level - 1):
                fh.write(f"    var{v} = '{gen_random_string()}'\n")

            # Last var, might need to be another config object
            if n > 0:
                # Last var is another nested config
                fh.write(f"    var{vars_per_level - 1} = NestedConfig{n - 1}()\n")
            else:
                # Last var is not a nested config
                fh.write(f"    var{vars_per_level - 1} = '{gen_random_string()}'\n")

            fh.write("\n")

        # Now, generate the top-level class
        fh.write("class BigTestConfig(VersionedObject):\n")

        for v in range(vars_per_level - 1):
            fh.write(f"    var{v} = '{gen_random_string()}'\n")

        fh.write(f"    var{vars_per_level - 1} = NestedConfig{nesting_levels - 1}()\n")

def measure(func, num_iterations):
    """
    Returns the median time taken to call a function, in milliseconds. The median is used so that
    a few slow calls, caused by other things running at the same time, don't affect the result.
    """
    times = []

    # Garbage collection takes a lot longer than the function itself, and only happens during
    # some of the calls, which causes big random spikes in the graph
    gc.collect()
    gc.disable()
    try:
        for _ in range(num_iterations):
            start = time.perf_counter()
            func()
            times.append((time.perf_counter() - start) * 1000)
    finally:
        gc.enable()

    return statistics.median(times)

def run_test_iterations(module_dir, index, nesting_levels, vars_per_level, num_iterations=25):
    # Generate module
    classname = f"big_test_class{index}"
    filename = os.path.join(module_dir, f"{classname}.py")
    generate_big_class(filename, nesting_levels, vars_per_level)

    # Import module
    importlib.invalidate_caches()
    big_test_class = importlib.import_module(f"{classname}")
    os.remove(filename)

    print(f"Generating data point #{index}")

    ser = Serializer()
    cfg = big_test_class.BigTestConfig()
    d = ser.to_dict(cfg)
    j = ser.to_json(cfg)

    return (
        len(j),
        measure(big_test_class.BigTestConfig, num_iterations),
        measure(lambda: ser.to_dict(cfg), num_iterations),
        measure(lambda: ser.to_json(cfg), num_iterations),
        measure(lambda: ser.from_dict(d, cfg, validate=False), num_iterations),
        measure(lambda: ser.from_json(j, cfg, validate=False), num_iterations),
    )

def main(module_dir):
    json_lens = []
    init_times = []
    to_dict_times = []
    to_json_times = []
    from_dict_times = []
    from_json_times = []

    nesting_levels = []
    vars_per_levels = []

    def generate_data_point(index, nesting_level, vars_per_level):
        nesting_levels.append(nesting_level)
        vars_per_levels.append(vars_per_level)

        json_len, init_time, to_dict_time, to_json_time, from_dict_time, from_json_time = run_test_iterations(module_dir, index, nesting_level, vars_per_level)
        json_lens.append(json_len)
        init_times.append(init_time)
        to_dict_times.append(to_dict_time)
        to_json_times.append(to_json_time)
        from_dict_times.append(from_dict_time)
        from_json_times.append(from_json_time)

    # Larger data
    #generate_data_point(0, 10, 10)
    #generate_data_point(1, 10, 50)
    #generate_data_point(2, 10, 100)
    #generate_data_point(3, 20, 100)
    #generate_data_point(4, 20, 150)
    #generate_data_point(5, 20, 200)
    #generate_data_point(6, 40, 200)
    #generate_data_point(7, 40, 250)
    #generate_data_point(8, 40, 300)
    #generate_data_point(9, 60, 300)
    #generate_data_point(10, 60, 350)
    #generate_data_point(11, 60, 400)
    #generate_data_point(12, 80, 400)
    #generate_data_point(13, 80, 450)
    #generate_data_point(14, 80, 500)
    #generate_data_point(15, 90, 500)
    #generate_data_point(16, 90, 550)
    #generate_data_point(17, 90, 600)
    #generate_data_point(18, 100, 600)

    # Smaller data
    generate_data_point(0, 10, 10)
    generate_data_point(1, 10, 20)
    generate_data_point(2, 10, 40)
    generate_data_point(3, 20, 40)
    generate_data_point(4, 20, 60)
    generate_data_point(5, 20, 80)
    generate_data_point(6, 40, 80)
    generate_data_point(7, 40, 100)
    generate_data_point(8, 40, 120)
    generate_data_point(9, 60, 120)
    generate_data_point(10, 60, 140)
    generate_data_point(11, 60, 160)
    generate_data_point(12, 80, 160)
    generate_data_point(13, 80, 180)
    generate_data_point(14, 80, 200)
    generate_data_point(15, 90, 200)
    generate_data_point(16, 90, 220)
    generate_data_point(17, 90, 240)
    generate_data_point(18, 100, 240)

    fig, ax1 = plt.subplots()

    ax2 = ax1.twiny()
    ax2.set_xlabel('Deepest sub-object nesting level', fontweight='bold')
    ax2.set_xlim(nesting_levels[0], nesting_levels[-1])

    ax3 = ax1.twiny()
    ax3.set_xlabel('Attribute count per nested sub-object', fontweight='bold')
    ax3.set_xlim(vars_per_levels[0], vars_per_levels[-1])
    ax3.spines["top"].set_position(("axes", 1.09))

    ax1.grid(linestyle='dotted')

    ax2.get_xaxis().set_major_formatter(matplotlib.ticker.FuncFormatter(lambda x, p: str(int(x))))
    ax3.get_xaxis().set_major_formatter(matplotlib.ticker.FuncFormatter(lambda x, p: str(int(x))))

    ax1.plot(json_lens, to_dict_times, label='time to complete to_dict()')
    ax1.plot(json_lens, from_dict_times, label='time to complete from_dict()')
    ax1.plot(json_lens, init_times, label='time to create object instance')

    l = ax1.get_xlim()
    l2 = ax2.get_xlim()
    f = lambda x : l2[0]+(x-l[0])/(l[1]-l[0])*(l2[1]-l2[0])
    ticks = f(ax1.get_xticks())
    ax2.xaxis.set_major_locator(matplotlib.ticker.FixedLocator(ticks))

    l = ax1.get_xlim()
    l2 = ax3.get_xlim()
    f = lambda x : l2[0]+(x-l[0])/(l[1]-l[0])*(l2[1]-l2[0])
    ticks = f(ax1.get_xticks())
    ax3.xaxis.set_major_locator(matplotlib.ticker.FixedLocator(ticks))

    ax1.set_xlabel('JSON string size in bytes', fontweight='bold')
    ax1.set_ylabel('Time in milliseconds', fontweight='bold')
    ax1.get_xaxis().set_major_formatter(matplotlib.ticker.FuncFormatter(lambda x, p: format(int(x), ',')))
    ax1.legend(bbox_to_anchor=(0,1), loc='upper left', ncol=1)

    plt.show()

if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as module_dir:
        sys.path.insert(0, module_dir)
        main(module_dir)
