"""Get an app with bench's own code. Run by the agent with bench's Python, from the bench.

Reads {"url", "branch"} as JSON on stdin. This is `bench get-app` minus its final step,
which restarts every bench process (and on this server would try sudo); the agent leaves
the restart to an administrator.
"""

import json
import sys

from bench.app import App
from bench.bench import Bench


def main():
	request = json.loads(sys.stdin.read())
	app = App(request["url"], branch=request["branch"], bench=Bench("."))
	app.get()
	app.install(skip_assets=False, restart_bench=False)


if __name__ == "__main__":
	main()
