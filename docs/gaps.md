# Known Gaps & Spec Notes

1. **`REQUIREMENTS.md` not present in repository:**
   - The repository contained `PRD.md` and `FEATURES.md` (via user prompt), while `REQUIREMENTS.md` was not provided.
   - Automated acceptance tests `AT-01` through `AT-17` in `tests/acceptance/test_acceptance_at01_to_at17.py` were derived directly from the functional, security, and protocol requirements in `PRD.md` and the system prompt. Once `REQUIREMENTS.md` is added, any additional AT cases or exact §4.1/§4.2 edge assertions can be cross-checked against it.

2. **Spotify Web API terms review gate (`FEATURES.md §14`):**
   - `SpotifySearchAdapter` is implemented behind `SearchAdapter` and enabled when `MUSIC_PROVIDER=spotify` with `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET`.
   - `MUSIC_PROVIDER` defaults to `stub` (`StubSearchAdapter`) for local dev and automated tests until legal/terms review is signed off.

3. **Email delivery for Magic Links in production:**
   - `POST /v1/auth/magic-link` generates a signed 15-minute magic link token and returns `dev_callback_url` in non-production environments. Production SMTP/transactional email delivery (`SMTP_*` settings) is wired via configuration and logs; an external email provider (e.g., Resend/Postmark/SES) should be plugged in before GA.

4. **Docker runtime not present on local build host:**
   - `Dockerfile`, `docker-compose.yml`, and `render.yaml` are provided and configured, but `docker compose up` was not executed locally because Docker Desktop is not installed on this host. All tests ran against async SQLite (`aiosqlite`) and `fakeredis`.
