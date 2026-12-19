"""An offline Kalshi stand-in for subprocess tests: no games, no network. Used via RUNMON_TEST_CLIENT=offline_client:Client."""


class Client:
    n_requests = 0
    last_date_header = None

    def get(self, path, retries=7, **params):
        Client.n_requests += 1
        if path == "/milestones":
            return {"milestones": [], "cursor": ""}
        raise RuntimeError("offline client: " + path)
