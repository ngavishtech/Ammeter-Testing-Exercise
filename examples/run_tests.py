"""Minimal use of the framework API. Run from the project root: python -m examples.run_tests"""
from src.testing.test_framework import AmmeterTestFramework


def main():
    # Create the test framework (starts the emulators, closes them on exit)
    with AmmeterTestFramework() as framework:
        # Run a test for every ammeter type - same call, same result schema
        results = {name: framework.run_test(name) for name in ["greenlee", "entes", "circutor"]}

    # Compare results
    for ammeter_type, result in results.items():
        stats = result["summary"]["statistics"]
        print(f"{ammeter_type:<9} {result['status']:<8} mean={stats['mean']:.6g} "
              f"median={stats['median']:.6g} std={stats['std']:.6g} run_id={result['run_id']}")


if __name__ == "__main__":
    main()
