"""Print an inactive n8n workflow. Bind the header auth credential after import."""
import json
from uuid import NAMESPACE_URL, uuid5

from research_desk.retrieval import ORIGINS

NAMES = ["Research webhook", "Search needed", "SearXNG search", "Select approved URLs", "Approved URLs found", "Firecrawl scrape", "Collect sources"]
HTTP_OPTIONS = {"timeout": 14000, "redirect": {"redirect": {"followRedirects": False}}}
HOSTS = json.dumps(sorted(ORIGINS))
CHECK_URL = r"""
function approved(value) {
  if (typeof value !== 'string' || value.length > 1800 || /[\x00-\x20\\\x7f<>#]/.test(value)) return false;
  const match = /^https:\/\/([^/?]+)(?:[/?]|$)/.exec(value);
  return !!match && HOSTS.includes(match[1]);
}
""".replace("HOSTS", HOSTS)


def node(index, kind, version, parameters, **kwargs):
    name = NAMES[index]
    return {
        "name": name, "id": str(uuid5(NAMESPACE_URL, f"research-desk:{name}")),
        "type": f"n8n-nodes-base.{kind}", "typeVersion": version,
        "parameters": parameters, "position": [index * 240, 0], **kwargs,
    }


def workflow():
    nodes = [
        node(0, "webhook", 2.1, {
            "httpMethod": "POST", "path": "research-desk", "authentication": "headerAuth",
            "responseMode": "lastNode", "responseData": "firstEntryJson",
        }, webhookId=str(uuid5(NAMESPACE_URL, "research-desk:protected-webhook"))),
        node(1, "if", 2.2, {"conditions": {
            "options": {"caseSensitive": True, "typeValidation": "strict", "version": 2},
            "conditions": [{
                "id": "is-direct", "leftValue": "={{ $json.body.url === null }}", "rightValue": True,
                "operator": {"type": "boolean", "operation": "true", "singleValue": True},
            }],
            "combinator": "and",
        }}),
        node(2, "httpRequest", 4.2, {
            "url": "http://searxng.example.internal:8080/search", "sendQuery": True,
            "queryParameters": {"parameters": [
                {"name": "q", "value": "={{ $json.body.query }}"},
                {"name": "format", "value": "json"},
            ]},
            "options": HTTP_OPTIONS,
        }),
        node(3, "code", 2, {"jsCode": CHECK_URL + """
const body = $('Research webhook').first().json.body;
const results = body.url === null ? ($input.first().json.results || []).map(item => item.url) : [body.url];
const urls = [...new Set(results.filter(approved))].slice(0, 5);
return urls.length ? urls.map(url => ({json: {url}})) : [{json: {skip: true}}];
"""}),
        node(4, "if", 2.2, {"conditions": {
            "options": {"caseSensitive": True, "typeValidation": "strict", "version": 2},
            "conditions": [{
                "id": "has-approved-url", "leftValue": "={{ !$json.skip }}", "rightValue": True,
                "operator": {"type": "boolean", "operation": "true", "singleValue": True},
            }],
            "combinator": "and",
        }}),
        node(5, "httpRequest", 4.2, {
            "method": "POST", "url": "http://firecrawl.example.internal:3002/v2/scrape",
            "sendBody": True, "specifyBody": "json",
            "jsonBody": """={{ JSON.stringify({ url: $json.url, formats: ['markdown'],
                onlyMainContent: true, timeout: 12000 }) }}""",
            "options": HTTP_OPTIONS,
        }, onError="continueRegularOutput"),
        node(6, "code", 2, {"jsCode": CHECK_URL + """
const sources = [];
for (const item of $input.all()) {
  const page = item.json.data;
  if (!page || typeof page.markdown !== 'string') continue;
  const url = page.metadata?.url || page.metadata?.sourceURL;
  if (!approved(url)) continue;
  sources.push({url, title: String(page.metadata?.title || url).slice(0, 200), text: page.markdown.slice(0, 5000)});
}
return [{json: {sources}}];
"""}),
    ]

    def links(*routes):
        return {"main": [[{"node": NAMES[i], "type": "main", "index": 0} for i in group] for group in routes]}

    return {
        "name": "Research Desk public documentation", "active": False, "nodes": nodes,
        "connections": {
            NAMES[0]: links([1]), NAMES[1]: links([2], [3]), NAMES[2]: links([3]),
            NAMES[3]: links([4]), NAMES[4]: links([5], [6]), NAMES[5]: links([6]),
        },
        "settings": {
            "executionOrder": "v1", "saveDataErrorExecution": "none", "saveDataSuccessExecution": "none",
            "saveManualExecutions": False, "executionTimeout": 65,
        },
    }


if __name__ == "__main__":
    print(json.dumps(workflow(), indent=2))
