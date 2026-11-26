import argparse
import json
import logging
import sys

from . import AGENT_VERSION
from .config import ConfigError, load


def main() -> int:
	parser = argparse.ArgumentParser(prog="server-monitor-agent", description="Server Monitoring agent")
	parser.add_argument("--config", help="path to agent.json (default: ~/.config/server-monitor/agent.json)")
	parser.add_argument("--print-sample", action="store_true", help="collect one sample, print it, send nothing")
	parser.add_argument("--version", action="version", version=AGENT_VERSION)
	args = parser.parse_args()
	logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)

	if args.print_sample:  # needs no config: useful for checking values against df/free
		from .collectors.system import SystemCollector, host_info

		print(json.dumps({"host": host_info(), "sample": SystemCollector().collect()}, indent=1))
		return 0

	from .runner import Agent, AlreadyRunning

	try:
		agent = Agent(load(args.config))
	except ConfigError as e:
		logging.error("configuration error: %s", e)
		return 2
	except AlreadyRunning as e:
		logging.info("%s; exiting", e)
		return 0
	agent.run()
	return 0


if __name__ == "__main__":
	sys.exit(main())
