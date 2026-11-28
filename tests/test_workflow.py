from uuid import UUID

from scripts.render_n8n_workflow import workflow


def test_imported_webhook_registers_the_documented_path():
    trigger = workflow()["nodes"][0]

    assert trigger["type"] == "n8n-nodes-base.webhook"
    assert trigger["parameters"]["path"] == "research-desk"
    assert trigger["parameters"]["authentication"] == "headerAuth"
    assert UUID(trigger["webhookId"]) == UUID(workflow()["nodes"][0]["webhookId"])
