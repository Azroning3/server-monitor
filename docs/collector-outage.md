# Case study: a collector goes offline

[Back to Server Monitor](../README.md)

## Signal

The operator needs to distinguish a missing source from a service outage. If cAdvisor stops responding, the bot no longer has current container data. Prometheus and the Linux host collector can still respond.

## Reproduction

Run `python3 bot/demo.py` from the repository root. The program reuses the bot's command handlers and swaps in a synthetic Prometheus endpoint. It turns cAdvisor off in the fixture after showing a healthy snapshot and one hour of analysis.

## Result

The bot reports an unavailable source and explains that the state of the containers cannot be confirmed. The analysis also works without an LLM key. The bot returns the numbers and marks a simulated CPU correlation as a hypothesis.

[View the recorded synthetic run](demo-output.txt).

In a real incident, first inspect the cAdvisor target in Prometheus and compare it with Node Exporter. If cAdvisor is unavailable, use a separate trusted source such as the host's Docker service to check the actual workload state. Wait for fresh samples before treating the Grafana panels as current.
