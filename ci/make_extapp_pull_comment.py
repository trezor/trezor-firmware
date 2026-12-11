import sys

RUN_ID = sys.argv[1]

REPORT_URL = f"https://data.trezor.io/dev/firmware/ui_report/{RUN_ID}"
CI_RUN_URL = f"https://github.com/trezor/trezor-firmware/actions/runs/{RUN_ID}"
# like ci/make_pull_comment.py, with the apps of sdk.yml's `device_test` as columns
APPS = ["testapp"]
MODELS = ["t3w1"]
# extapp device tests run in English only
LANG = "en"


def main():
    # a special marker for finding this comment (via CI)
    print("<!-- ui-comment-SDK -->")
    print_table(LANG)

    print(f"\nLatest CI run: [{RUN_ID}]({CI_RUN_URL})")


def print_table(lang):
    print(f"\n# `{lang}`\n")

    header = ["model"] + APPS
    print("|".join(header))
    print("|".join(["-"] * len(header)))

    for model in MODELS:
        row = [f"{model}"]
        for app in APPS:
            test_prefix = f"{REPORT_URL}/{model}-{lang}-extapp_device_test_{app}"

            job_img = f'<img src="{test_prefix}-status.png"/>'

            test_diff = f"[test]({test_prefix}-index.html)"
            test_screens = f"[all]({test_prefix}-differing_screens.html)"
            test_img = f'<img src="{test_prefix}-test_diff.png"/>'

            # no main diff: master has no app fixtures yet
            cell = f"{job_img} {test_diff}({test_screens}) {test_img}"
            row.append(cell)

        print("|".join(row))


if __name__ == "__main__":
    main()
