PYTHON := .venv/bin/python
export PATH := $(HOME)/.local/bin:$(PATH)

.PHONY: install setup system-packages run run-foreground stop status logs clean test \
	demo-happy-path demo-amf-overload demo-upf-failure \
	approve-remediation reject-remediation report events \
	inject-amf-overload inject-upf-failure degrade-gnb sam-sync-model

# WebKitGTK 4.1 is what the installed Agent Mesh Desktop binary links.
SYSTEM_PACKAGES := libwebkit2gtk-4.1-0 libgtk-3-0 libssl3

install: setup

setup: system-packages
	python3 -m venv .venv
	$(PYTHON) -m pip install -e ".[dev]"

system-packages:
	sudo apt-get update
	sudo apt-get install -y $(SYSTEM_PACKAGES)

run:
	mkdir -p .run data
	@if [ -f .run/pid ] && kill -0 $$(cat .run/pid) 2>/dev/null; then echo "already running"; exit 1; fi
	$(PYTHON) -m services.runtime > .run/lab.log 2>&1 & echo $$! > .run/pid
	$(PYTHON) -m cli.labctl wait-healthy

run-foreground:
	$(PYTHON) -m services.runtime

stop:
	@if [ -f .run/pid ]; then kill $$(cat .run/pid) 2>/dev/null || true; rm -f .run/pid; fi

status:
	$(PYTHON) -m cli.labctl status --lab-id "$(LAB_ID)"

logs:
	@test -f .run/lab.log && tail -n 80 -f .run/lab.log || echo "no log yet; run make run"

clean:
	$(MAKE) stop
	rm -rf data reports .run

test:
	$(PYTHON) -m pytest

demo-happy-path:
	$(PYTHON) -m cli.labctl demo-happy-path

demo-amf-overload:
	$(PYTHON) -m cli.labctl demo-amf-overload

demo-upf-failure:
	$(PYTHON) -m cli.labctl demo-upf-failure

approve-remediation:
	$(PYTHON) -m cli.labctl approve --lab-id "$(LAB_ID)" --incident-id "$(INCIDENT_ID)"

reject-remediation:
	$(PYTHON) -m cli.labctl reject --lab-id "$(LAB_ID)" --incident-id "$(INCIDENT_ID)"

report:
	$(PYTHON) -m cli.labctl report --lab-id "$(LAB_ID)"

events:
	$(PYTHON) -m cli.labctl events --lab-id "$(LAB_ID)" --follow

inject-amf-overload:
	$(PYTHON) -m cli.labctl inject-amf-overload --lab-id "$(LAB_ID)"

inject-upf-failure:
	$(PYTHON) -m cli.labctl inject-upf-failure --lab-id "$(LAB_ID)"

degrade-gnb:
	$(PYTHON) -m cli.labctl degrade-gnb --lab-id "$(LAB_ID)"

sam-sync-model:
	$(PYTHON) -m cli.labctl sam-sync-model
