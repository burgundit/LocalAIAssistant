import unittest
from lumi_hybrid_policy import Job, Route, route

class RoutingTests(unittest.TestCase):
    def test_local(self):
        self.assertEqual(route(Job(), local_ready=True), Route.LOCAL)
    def test_offline(self):
        self.assertEqual(route(Job(), local_ready=False), Route.QUEUE)
    def test_no_implicit_cloud(self):
        self.assertEqual(route(Job(urgent=True, estimated_tokens=10), local_ready=False,
                               remaining_tokens=100), Route.QUEUE)
    def test_budget(self):
        job = Job(urgent=True, estimated_tokens=10)
        self.assertEqual(route(job, local_ready=False, cloud_authorized=True,
                               remaining_tokens=9), Route.QUEUE)
        self.assertEqual(route(job, local_ready=False, cloud_authorized=True,
                               remaining_tokens=10), Route.CLOUD)
    def test_cloud_required(self):
        self.assertEqual(route(Job(requires_cloud=True), local_ready=True), Route.QUEUE)
    def test_invalid(self):
        with self.assertRaises(ValueError):
            route(Job(estimated_tokens=-1), local_ready=False)

if __name__ == "__main__":
    unittest.main()
