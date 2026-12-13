"""Locust load test targeting 2,000 rooms and 20,000 sockets with p95 < 250 ms (PERF-01, SCALE-01).

Run headless:
    locust -f loadtests/locustfile.py --headless -u 2000 -r 100 --host http://localhost:8000
"""

import json
import os
import time
import uuid

from locust import HttpUser, between, task
import websocket


class AuxRoomUser(HttpUser):
    wait_time = between(1.0, 3.0)

    def on_start(self) -> None:
        self.room_id = None
        self.invite_token = None
        self.session_token = None
        self.ws = None

        # Authenticate as host via magic link (dev mode) or join existing invite
        invite_env = os.getenv("AUX_LOADTEST_INVITE")
        if invite_env:
            self.invite_token = invite_env
        else:
            email = f"load-{uuid.uuid4().hex[:8]}@example.com"
            r1 = self.client.post("/v1/auth/magic-link", json={"email": email})
            if r1.status_code == 200 and r1.json().get("dev_callback_url"):
                cb = r1.json()["dev_callback_url"]
                tok = cb.split("token=")[-1]
                self.client.get(f"/v1/auth/callback?token={tok}")
                rc = self.client.post("/v1/rooms", json={"name": f"Load Room {uuid.uuid4().hex[:6]}"})
                if rc.status_code == 201:
                    data = rc.json()
                    self.room_id = data["room_id"]
                    self.invite_token = data["invite_token"]

        if self.invite_token:
            rj = self.client.post(
                f"/v1/rooms/{self.invite_token}/join",
                json={"display_name": f"Listener_{uuid.uuid4().hex[:4]}"},
            )
            if rj.status_code == 200:
                jdata = rj.json()
                self.room_id = jdata["room_id"]
                self.session_token = jdata["session_token"]
                ws_url = self.host.replace("http://", "ws://").replace("https://", "wss://")
                try:
                    self.ws = websocket.create_connection(
                        f"{ws_url}/v1/rooms/{self.room_id}/ws?token={self.session_token}",
                        timeout=5,
                    )
                    self.ws.recv()  # initial snapshot
                except Exception:
                    self.ws = None

    def on_stop(self) -> None:
        if self.ws is not None:
            try:
                self.ws.close()
            except Exception:
                pass

    @task(3)
    def clock_ping_ws(self) -> None:
        if not self.ws or not self.room_id:
            return
        start = time.perf_counter()
        try:
            self.ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "clock.ping",
                        "command_id": str(uuid.uuid4()),
                        "room_id": self.room_id,
                        "room_version": 0,
                        "payload": {"client_send_ms": int(time.time() * 1000)},
                    }
                )
            )
            self.ws.recv()
            elapsed_ms = (time.perf_counter() - start) * 1000
            self.environment.events.request.fire(
                request_type="WS",
                name="clock.ping",
                response_time=elapsed_ms,
                response_length=0,
                exception=None,
            )
        except Exception as exc:
            self.environment.events.request.fire(
                request_type="WS",
                name="clock.ping",
                response_time=(time.perf_counter() - start) * 1000,
                response_length=0,
                exception=exc,
            )

    @task(1)
    def add_track_ws(self) -> None:
        if not self.ws or not self.room_id:
            return
        start = time.perf_counter()
        try:
            self.ws.send(
                json.dumps(
                    {
                        "v": 1,
                        "type": "command.add_track",
                        "command_id": str(uuid.uuid4()),
                        "room_id": self.room_id,
                        "room_version": 0,
                        "payload": {
                            "source": "stub",
                            "provider_track_id": f"lt-{uuid.uuid4().hex[:8]}",
                            "title": "Load Test Track",
                            "artist": "Locust",
                            "duration_ms": 180000,
                        },
                    }
                )
            )
            self.ws.recv()
            elapsed_ms = (time.perf_counter() - start) * 1000
            self.environment.events.request.fire(
                request_type="WS",
                name="command.add_track",
                response_time=elapsed_ms,
                response_length=0,
                exception=None,
            )
        except Exception as exc:
            self.environment.events.request.fire(
                request_type="WS",
                name="command.add_track",
                response_time=(time.perf_counter() - start) * 1000,
                response_length=0,
                exception=exc,
            )
