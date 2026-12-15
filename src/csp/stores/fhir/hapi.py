import re
from datetime import timezone
from email.utils import parsedate_to_datetime

import httpx

from csp.core.as_of import HistoryUnavailable, _check_coverage, _instant, _window, query

_TYPE = re.compile(r"[A-Z][A-Za-z0-9]*")
_ID = re.compile(r"[A-Za-z0-9.-]{1,64}")
_VERSION = re.compile(r"[1-9][0-9]{0,63}")


class HapiHistoryStore:
    """Read HAPI R5 history using a trusted retention and release attestation."""

    def __init__(self, base_url, *, client=None, headers=None, page_size=50):
        try:
            self._base = httpx.URL(base_url.rstrip("/"))
        except httpx.InvalidURL:
            raise ValueError("Expected a valid FHIR service URL") from None
        if (
            self._base.scheme not in {"http", "https"}
            or not self._base.host
            or self._base.userinfo
            or self._base.query
            or self._base.fragment
        ):
            raise ValueError("Expected a FHIR service URL without credentials or query")
        if type(page_size) is not int or page_size < 1:
            raise ValueError("Expected a positive page size")
        self._client = client
        self._headers = httpx.Headers(headers)
        self._headers["Accept"] = "application/fhir+json"
        self._page_size = page_size

    def query(self, request, *, coverage=None):
        """Resolve a request using an independently supplied source attestation."""
        try:
            types = request["filters"]["resourceTypes"]
            if (
                not isinstance(types, list)
                or not types
                or not all(isinstance(kind, str) and _TYPE.fullmatch(kind) for kind in types)
            ):
                raise HistoryUnavailable("A history request requires explicit resource types")
            types = list(dict.fromkeys(types))
            if not isinstance(coverage, dict):
                raise HistoryUnavailable("A history request requires a source attestation")
            if "resourceTypes" in coverage and (
                not isinstance(coverage["resourceTypes"], list)
                or not all(
                    isinstance(kind, str) and _TYPE.fullmatch(kind)
                    for kind in coverage["resourceTypes"]
                )
            ):
                raise HistoryUnavailable("The source attestation has invalid resource types")
            cutoff = _instant(request["asOf"])
            window = _window(request["validTime"]) if "validTime" in request else None
            _check_coverage(
                request, {"source": str(self._base), **coverage}, cutoff, window, set(types)
            )
            if self._client is not None:
                return self._resolve(self._client, request, coverage, types)
            with httpx.Client() as client:
                return self._resolve(client, request, coverage, types)
        except HistoryUnavailable:
            raise
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, httpx.InvalidURL):
            raise HistoryUnavailable("Invalid history or coverage evidence") from None

    def _resolve(self, client, request, coverage, types):
        metadata = self._get(client, f"{self._base}/metadata").json()
        if metadata["resourceType"] != "CapabilityStatement" or not metadata[
            "fhirVersion"
        ].startswith("5."):
            raise HistoryUnavailable("The source does not advertise FHIR R5")
        supported = {
            resource["type"]
            for rest in metadata["rest"]
            if rest.get("mode") == "server"
            for resource in rest.get("resource", [])
            if resource.get("versioning") in {"versioned", "versioned-update"}
            and any(item["code"] == "history-type" for item in resource.get("interaction", []))
        }
        if not set(types) <= supported:
            raise HistoryUnavailable("The source does not advertise versioned type history")
        source = (
            metadata.get("implementation", {}).get("url")
            or metadata.get("software", {}).get("name")
            or str(self._base)
        )
        if coverage.get("source", source) != source:
            raise HistoryUnavailable("The source does not match the coverage attestation")

        resources, cuts, states = [], [coverage["cut"]], []
        for kind in types:
            versions, cut, state = self._history(client, kind)
            resources.extend(versions)
            cuts.append(cut)
            states.append((kind, state))
        for kind, state in states:
            self._verify_head(client, kind, state)
        effective = {
            "manifestVersion": coverage["manifestVersion"],
            "channel": coverage["channel"],
            "patient": coverage["patient"],
            "source": source,
            "cut": min(cuts, key=_instant),
            "resourceTypes": types,
        }
        if "window" in coverage:
            effective["window"] = coverage["window"]
        return query(
            request,
            resources,
            coverage=effective,
        )

    def _get(self, client, url, *, etag=None):
        headers = self._headers.copy()
        if etag is not None:
            headers["If-None-Match"] = etag
        else:
            headers.pop("If-None-Match", None)
        try:
            response = client.get(url, headers=headers, follow_redirects=False)
        except httpx.HTTPError:
            raise HistoryUnavailable("The FHIR source could not be read") from None
        if response.status_code != 200 and not (etag is not None and response.status_code == 304):
            raise HistoryUnavailable("The FHIR source did not return history evidence")
        return response

    def _history_url(self, kind, count):
        return httpx.URL(f"{self._base}/{kind}/_history", params={"_count": count})

    def _next_url(self, current, link, path):
        url = current.join(link)
        if (
            (url.scheme, url.netloc) != (self._base.scheme, self._base.netloc)
            or url.userinfo
            or url.fragment
            or not (
                url.path == path
                or (
                    url.path.rstrip("/") == self._base.path.rstrip("/")
                    and url.params.get("_getpages")
                )
            )
        ):
            raise HistoryUnavailable("The source returned an invalid history page link")
        return url

    def _history(self, client, kind):
        url = self._history_url(kind, self._page_size)
        path, seen, versions = url.path, set(), []
        while url not in seen:
            response = self._get(client, url)
            bundle, total, entries = _read_bundle(response, kind)
            if not seen:
                state = (total, _head(entries), response.headers.get("ETag"))
                cut = _server_cut(bundle, response)
            elif total != state[0]:
                raise HistoryUnavailable("The source history count changed between pages")
            seen.add(url)
            versions.extend(entries)
            links = [link["url"] for link in bundle.get("link", []) if link["relation"] == "next"]
            if not links:
                break
            if len(links) != 1 or not entries:
                raise HistoryUnavailable("The source returned invalid history pagination")
            url = self._next_url(url, links[0], path)
        else:
            raise HistoryUnavailable("The source repeated a history page link")
        _check_versions(versions, state[0])
        return versions, cut, state

    def _verify_head(self, client, kind, state):
        total, head, etag = state
        response = self._get(client, self._history_url(kind, 1), etag=etag)
        if response.status_code == 304:
            return
        _, current_total, entries = _read_bundle(response, kind)
        if (current_total, _head(entries), response.headers.get("ETag")) != (total, head, etag):
            raise HistoryUnavailable("The source history changed during pagination")


def _read_bundle(response, kind):
    bundle = response.json()
    if bundle["resourceType"] != "Bundle" or bundle["type"] != "history":
        raise HistoryUnavailable("The source did not return a history bundle")
    total = bundle.get("total")
    if "total" in bundle and (type(total) is not int or total < 0):
        raise HistoryUnavailable("The source returned an invalid history count")
    return bundle, total, [_version(entry, kind) for entry in bundle.get("entry", [])]


def _server_cut(bundle, response):
    if "timestamp" in bundle:
        cut = bundle["timestamp"]
    else:
        date = parsedate_to_datetime(response.headers["Date"])
        if date.tzinfo is None:
            raise ValueError
        cut = date.astimezone(timezone.utc).isoformat()
    _instant(cut)
    return cut


def _version(entry, kind):
    resource = entry.get("resource")
    if entry.get("request", {}).get("method") == "DELETE":
        resource_type, resource_id, history, version = entry["request"]["url"].split("/")
        if history != "_history":
            raise HistoryUnavailable("The source did not identify a deleted version")
        resource = {
            "resourceType": resource_type,
            "id": resource_id,
            "status": "entered-in-error",
            "meta": {
                "versionId": version,
                "lastUpdated": entry["response"]["lastModified"],
            },
        }
    if (
        resource["resourceType"] != kind
        or not _ID.fullmatch(resource["id"])
        or not _VERSION.fullmatch(resource["meta"]["versionId"])
    ):
        raise HistoryUnavailable("The source did not identify a history version")
    _instant(resource["meta"]["lastUpdated"])
    return resource


def _head(entries):
    if not entries:
        return None
    first = entries[0]
    return (
        first["resourceType"],
        first["id"],
        first["meta"]["versionId"],
        first["meta"]["lastUpdated"],
    )


def _check_versions(versions, total):
    if total is not None and len(versions) != total:
        raise HistoryUnavailable("The source history count does not match the collected versions")
    by_id = {}
    for resource in versions:
        by_id.setdefault(resource["id"], []).append(int(resource["meta"]["versionId"]))
    for sequence in by_id.values():
        if sorted(sequence) != list(range(1, len(sequence) + 1)):
            raise HistoryUnavailable("The source history has missing or repeated versions")
