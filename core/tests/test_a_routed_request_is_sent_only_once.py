from types import SimpleNamespace

import pytest

from paperpull_core import redirects


@pytest.mark.parametrize("status, action", [(200, "fulfill"), (302, "abort"),
                                             (304, "abort"), (None, "abort")])
def test_a_routed_request_is_sent_once_and_only_a_nonredirect_answer_is_returned(status, action):
    done = []
    answer = SimpleNamespace(status=status, dispose=lambda: done.append("dispose"))

    def fetch(*, max_redirects):
        assert max_redirects == 0
        done.append("fetch")
        if status is None:
            raise RuntimeError()
        return answer

    def fulfill(*, response):
        assert response is answer
        done.append("fulfill")

    route = SimpleNamespace(fetch=fetch, fulfill=fulfill, abort=lambda: done.append("abort"))
    redirects.forward_once(route)
    assert done == ["fetch", action] + (["dispose"] if status is not None else [])
