import unittest
from pathlib import Path


def load_tests(loader: unittest.TestLoader, standard_tests: unittest.TestSuite, pattern: str | None):
    """
    Used by `python -m unittest discover -s tests -t .` (as on CI.)

    The Gen 3 end-to-end tests from upstream (`BotTestCase` in `tests/utility.py`) load
    Emerald, Ruby or FireRed save states. This fork only accepts Gen 2 ROMs, so those tests
    cannot run anymore and are reported as skipped instead of failing.
    """
    tests_directory = Path(__file__).parent
    package_tests = loader.discover(
        start_dir=str(tests_directory), pattern=pattern or "test*.py", top_level_dir=str(tests_directory.parent)
    )
    try:
        from tests.utility import BotTestCase
    except ImportError:
        BotTestCase = None

    def skip_gen3_tests(suite: unittest.TestSuite) -> unittest.TestSuite:
        result = unittest.TestSuite()
        for test in suite:
            if isinstance(test, unittest.TestSuite):
                result.addTest(skip_gen3_tests(test))
            elif BotTestCase is not None and isinstance(test, BotTestCase):
                method = getattr(test, test._testMethodName)
                setattr(test, test._testMethodName, unittest.skip("needs a Gen 3 ROM")(method))
                result.addTest(test)
            else:
                result.addTest(test)
        return result

    standard_tests.addTests(skip_gen3_tests(package_tests))
    return standard_tests
