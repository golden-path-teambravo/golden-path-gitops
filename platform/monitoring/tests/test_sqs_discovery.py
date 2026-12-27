import re
import unittest
from pathlib import Path

import yaml


VALUES = Path(__file__).resolve().parents[1] / "values.yaml"


class DiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        values = yaml.safe_load(VALUES.read_text())

        manifests = values["extraManifests"]

        configmap = next(
            item for item in manifests
            if item["kind"] == "ConfigMap"
            and item["metadata"]["name"] == "sqs-monitoring"
        )

        monitor = next(
            item for item in manifests
            if item["kind"] == "ServiceMonitor"
            and item["metadata"]["name"] == "sqs-monitoring"
        )

        deployment = next(
            item for item in manifests
            if item["kind"] == "Deployment"
            and item["metadata"]["name"] == "sqs-monitoring"
        )

        cls.exporter_args = next(
            container["args"]
            for container in deployment["spec"]["template"]["spec"]["containers"]
            if container["name"] == "yace"
        )

        cls.config = yaml.safe_load(
            configmap["data"]["config.yml"]
        )

        cls.relabel = monitor["spec"]["endpoints"][0][
            "metricRelabelings"
        ]

    def apply_relabel(self, labels):
        """Simulate the configured Prometheus replace/drop rules."""
        labels = dict(labels)

        for rule in self.relabel:
            value = rule.get("separator", ";").join(
                labels.get(name, "")
                for name in rule["sourceLabels"]
            )

            match = re.fullmatch(
                rule.get("regex", "(.*)"), value
            )

            if not match:
                continue

            action = rule.get("action", "replace")

            if action == "drop":
                return None

            if action != "replace":
                raise AssertionError(
                    f"Unsupported relabelling action: {action}"
                )

            replacement = rule.get("replacement", "$1")

            replacement = re.sub(
                r"\$(\d+)",
                lambda m: match.group(int(m.group(1))) or "",
                replacement,
            )

            labels[rule["targetLabel"]] = replacement

        return labels

    def discovery_labels(self, queue, env="dev"):
        return {
            "__name__": (
                "aws_sqs_approximate_number_of_messages_visible_maximum"
            ),
            "dimension_QueueName": queue,
            "tag_team": "growth",
            "tag_service": "eid-e2e-web",
            "tag_environment": env,
        }

    def test_only_legacy_queues_are_static(self):
        self.assertEqual(
            {job["name"] for job in self.config["static"]},
            {
                "linkly-hello-worker",
                "linkly-hello-worker-dlq",
            },
        )

    def test_discovery_scope(self):
        (job,) = self.config["discovery"]["jobs"]

        self.assertEqual(job["type"], "AWS/SQS")
        self.assertEqual(job["regions"], ["eu-west-2"])
        self.assertEqual(
            job["dimensionNameRequirements"], ["QueueName"]
        )

        filters = {
            pair["key"]: pair["value"]
            for pair in job["searchTags"]
        }

        self.assertIsNotNone(
            re.fullmatch(filters["team"], "growth")
        )
        self.assertIsNone(
            re.fullmatch(filters["team"], "platform")
        )
        self.assertIsNone(
            re.fullmatch(filters["environment"], "shared")
        )

    def test_discovery_exports_ownership_tags(self):
        tags = self.config["discovery"][
            "exportedTagsOnMetrics"
        ]["AWS/SQS"]

        self.assertEqual(
            set(tags), {"team", "service", "environment"}
        )

    def test_missing_metrics_not_converted_to_zero(self):
        for job in (
            self.config["discovery"]["jobs"]
            + self.config["static"]
        ):
            for metric in job["metrics"]:
                self.assertIs(metric["nilToZero"], False)

    def test_dynamic_main_queue(self):
        result = self.apply_relabel(
            self.discovery_labels("linkly-eid-e2e-web-dev")
        )

        self.assertEqual(result["team"], "growth")
        self.assertEqual(result["service"], "eid-e2e-web")
        self.assertEqual(result["environment"], "dev")
        self.assertEqual(result["queue_type"], "main")

    def test_dynamic_dead_letter_queue(self):
        result = self.apply_relabel(
            self.discovery_labels(
                "linkly-eid-e2e-web-dev-dlq"
            )
        )

        self.assertEqual(result["queue_type"], "dlq")

    def test_prod_queue(self):
        result = self.apply_relabel(
            self.discovery_labels(
                "linkly-eid-e2e-web-prod",
                env="prod",
            )
        )

        self.assertEqual(result["environment"], "prod")
        self.assertEqual(result["queue_type"], "main")

    def test_discovery_info_metric(self):
        result = self.apply_relabel({
            "__name__": "aws_sqs_info",
            "name": (
                "arn:aws:sqs:eu-west-2:111122223333:"
                "linkly-eid-e2e-web-dev-dlq"
            ),
            "tag_team": "growth",
            "tag_service": "eid-e2e-web",
            "tag_environment": "dev",
        })

        self.assertEqual(
            result["dimension_QueueName"],
            "linkly-eid-e2e-web-dev-dlq",
        )
        self.assertEqual(result["queue_type"], "dlq")

    def test_discovery_without_listed_cloudwatch_metrics(self):
        # YACE v0.69.0 requires this feature when ListMetrics
        # returns no metrics for an entire discovery job.
        self.assertIn(
            "--enable-feature=always-return-info-metrics",
            self.exporter_args,
        )

        # Only discovery information is available.
        for suffix, queue_type in (("", "main"), ("-dlq", "dlq")):
            queue = "linkly-eid-e2e-web-dev" + suffix

            with self.subTest(queue=queue):
                result = self.apply_relabel({
                    "__name__": "aws_sqs_info",
                    "name": (
                        "arn:aws:sqs:eu-west-2:111122223333:"
                        + queue
                    ),
                    "tag_team": "growth",
                    "tag_service": "eid-e2e-web",
                    "tag_environment": "dev",
                })

                self.assertIsNotNone(result)
                self.assertEqual(result["dimension_QueueName"], queue)
                self.assertEqual(result["queue_type"], queue_type)
                self.assertEqual(result["team"], "growth")
                self.assertEqual(result["service"], "eid-e2e-web")
                self.assertEqual(result["environment"], "dev")

    def test_legacy_static_metrics(self):
        result = self.apply_relabel({
            "__name__": (
                "aws_sqs_approximate_number_of_messages_visible_maximum"
            ),
            "dimension_QueueName": "linkly-hello-worker",
            "custom_tag_team": "platform",
            "custom_tag_service": "hello-worker",
            "custom_tag_environment": "shared",
            "custom_tag_queue_type": "main",
        })

        self.assertEqual(result["team"], "platform")
        self.assertEqual(result["queue_type"], "main")

    def test_environment_mismatch_dropped(self):
        result = self.apply_relabel(
            self.discovery_labels(
                "linkly-eid-e2e-web-prod",
                env="dev",
            )
        )

        self.assertIsNone(result)

    def test_unclassified_queue_dropped(self):
        result = self.apply_relabel(
            self.discovery_labels("unrelated-queue")
        )

        self.assertIsNone(result)

    def test_exporter_metric_retained(self):
        labels = {"__name__": "yace_cloudwatch_requests_total"}

        self.assertEqual(
            self.apply_relabel(labels), labels
        )


if __name__ == "__main__":
    unittest.main()
