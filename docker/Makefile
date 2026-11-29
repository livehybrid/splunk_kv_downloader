# Local docker loop for the kv_downloader integration suite.
.PHONY: stage up test down
# Assemble the app as CI does, vendoring lib/ from requirements.txt (needs python3.13).
stage:
	cd .. && rm -r -f stage && mkdir -p stage/kv_downloader && \
	  cp -r bin default app.manifest README.md stage/kv_downloader/ && \
	  python3.13 -m pip install --no-compile --only-binary=:all: --target stage/kv_downloader/lib -r requirements.txt
up:
	docker compose up -d --wait --wait-timeout 360
test:
	SPLUNK_MGMT_URL=https://127.0.0.1:8089 SPLUNK_PASSWORD=Changeme1! SPLUNK_CONTAINER=kv_downloader_splunk pytest ../tests/ -v -ra
down:
	docker compose down -v || true
