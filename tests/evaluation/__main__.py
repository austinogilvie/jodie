"""Print the evaluation report: ``python3 -m tests.evaluation [--max-orders N] [--examples N]``."""

import argparse

from .runner import evaluate, format_report, parse_current


def main() -> None:
    parser = argparse.ArgumentParser(prog="python3 -m tests.evaluation", description=__doc__)
    parser.add_argument("--max-orders", type=int, default=24,
                        help="argument orders tried per contact (default 24)")
    parser.add_argument("--examples", type=int, default=1,
                        help="failing orders shown per contact (default 1)")
    options = parser.parse_args()
    print(format_report(evaluate(parse_current, max_orders=options.max_orders),
                        examples=options.examples))


if __name__ == "__main__":
    main()
