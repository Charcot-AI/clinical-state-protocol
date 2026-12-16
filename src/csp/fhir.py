"""FHIR R5 profile: resource versions become item versions, and a source serves them."""

import re
from base64 import b64decode
from copy import deepcopy
from datetime import timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256

from csp.core import HistoryUnavailable, check_coverage, instant, present

PROFILE = "http://hl7.org/fhir/R5"

_SMART_SCOPE = re.compile(r"(?:patient|user|system)/(\*|[A-Z][A-Za-z]+)\.(read|[cruds]+)")
_TYPE = re.compile(r"[A-Z][A-Za-z0-9]*")
_ID = re.compile(r"[A-Za-z0-9.-]{1,64}")
_VERSION = re.compile(r"[1-9][0-9]{0,63}")
# Valid time, in order of preference. A few resource types keep it in their own field.
_VALID_TIME = (
    "effectiveDateTime",
    "effectiveInstant",
    "effectivePeriod",
    "occurrenceDateTime",
    "occurrencePeriod",
)
_VALID_TIME_BY_TYPE = {"ImagingStudy": ("started",), "DocumentReference": ("period", "date")}
# The element of each resource type that holds its FHIR Attachments.
_FILES = {"DocumentReference": "content", "DiagnosticReport": "presentedForm"}
_DEFAULT_POLICY = {"historical": "1", "current": "1"}
# Codes of the HL7 "AI Transparency on FHIR" guide, reused for the export of a Turn.
_AI_ASSERTED = {
    "system": "http://terminology.hl7.org/CodeSystem/v3-ObservationValue",
    "code": "AIAST",
    "display": "Artificial Intelligence asserted",
}
_AI_DEVICE = {
    "coding": [
        {
            "system": "http://terminology.hl7.org/CodeSystem/AIdeviceTypeCS",
            "code": "Artificial-Intelligence",
        }
    ]
}
_AUTHOR = {
    "coding": [
        {
            "system": "http://terminology.hl7.org/CodeSystem/provenance-participant-type",
            "code": "author",
        }
    ]
}


def _reference(value):
    return value.get("reference") if isinstance(value, dict) else None


def _context(resource):
    if resource["resourceType"] != "DocumentReference":
        return _reference(resource.get("encounter"))
    # A document lists its encounters and episodes of care together.
    references = map(_reference, resource.get("context") or ())
    return next((ref for ref in references if ref and ref.startswith("Encounter/")), None)


def _valid_time(resource):
    fields = (*_VALID_TIME, *_VALID_TIME_BY_TYPE.get(resource["resourceType"], ()))
    value = next((resource[field] for field in fields if field in resource), None)
    try:
        if isinstance(value, dict):
            value = {"start": value["start"], "end": value["end"]}
            if instant(value["start"]) > instant(value["end"]):
                return None
        else:
            instant(value)
    # A partial date or an open period cannot be compared with a window, and a
    # later field must not stand in for it.
    except (KeyError, ValueError):
        return None
    return value


def _available_at(resource, withdrawn):
    updated = resource.get("meta", {}).get("lastUpdated")
    if resource["resourceType"] != "Observation" or withdrawn:
        return updated
    # A result is stored before it is released; the caller sees it at the later instant.
    try:
        issued = resource["issued"]
        return issued if instant(issued) > instant(updated) else updated
    except (KeyError, ValueError):
        return None


def _lift(resource):
    """Split a resource into its content without inline bytes and the files lifted out."""
    field = _FILES.get(resource["resourceType"])
    if not isinstance(resource.get(field), list):
        return resource, [], {}
    entries, descriptors, files = [], [], {}
    for entry in resource[field]:
        # A document wraps each Attachment in a `content` entry; a report lists them directly.
        holder = entry.get("attachment") if field == "content" else entry
        try:
            # FHIR allows whitespace inside base64Binary, such as line breaks.
            data = b64decode("".join(holder["data"].split()), validate=True)
        # Without inline bytes there is nothing to hash, so the entry stays as it is.
        except (AttributeError, KeyError, TypeError, ValueError):
            entries.append(entry)
            continue
        digest = sha256(data).hexdigest()
        media_type = holder.get("contentType") or "application/octet-stream"
        descriptors.append({"mediaType": media_type, "size": len(data), "digest": digest})
        files[digest] = data
        holder = {key: value for key, value in holder.items() if key != "data"}
        entries.append({**entry, "attachment": holder} if field == "content" else holder)
    return {**resource, field: entries}, descriptors, files


def to_item(resource):
    """Convert one FHIR R5 resource version into an item version."""
    withdrawn = resource.get("status") == "entered-in-error"
    content, descriptors, _ = _lift(resource)
    item = {
        "reference": f"{resource['resourceType']}/{resource['id']}",
        "version": resource.get("meta", {}).get("versionId"),
        "type": resource["resourceType"],
        "subject": _reference(resource.get("subject") or resource.get("patient")),
        "context": _context(resource),
        "validTime": _valid_time(resource),
        # The core refuses a version whose availability the resource does not state.
        "availableAt": _available_at(resource, withdrawn),
        # The snapshot describes a file and never carries its bytes.
        "content": content,
        "attachments": descriptors or None,
        "withdrawn": withdrawn or None,
    }
    return present(item)


def label(resource):
    """Return the resource marked as produced or changed by AI, as a resource-level label."""
    meta = resource.get("meta", {})
    labels = [entry for entry in meta.get("security", ()) if entry != _AI_ASSERTED]
    return resource | {"meta": meta | {"security": [*labels, _AI_ASSERTED]}}


def _used(kind, digest):
    # A Snapshot and a file are not FHIR resources, so each is named by its digest.
    return {"role": "source", "what": {"identifier": {"type": {"text": kind}, "value": digest}}}


def _model(producer):
    """Describe the model as a device. The producer is free-form, so every detail is optional."""
    model = producer.get("model") if isinstance(producer, dict) else None
    model = model if isinstance(model, dict) else {}
    device = {"resourceType": "Device", "id": "model", "type": [_AI_DEVICE]}
    if isinstance(model.get("id"), str) and model["id"]:
        device["name"] = [{"value": model["id"], "type": "user-friendly-name"}]
    if isinstance(model.get("version"), str) and model["version"]:
        device["version"] = [{"value": model["version"]}]
    return device


def to_provenance(turn, targets):
    """Convert a Turn into an R5 Provenance about the resources its output was saved as."""
    # `targets` are the references the source assigned to the saved output.
    targets = list(targets)
    if not targets:
        raise ValueError("A Provenance needs the reference of at least one saved output")
    entities = []
    for received in turn["input"]:
        entities.append(_used("snapshotDigest", received["snapshotDigest"]))
        entities += [
            _used("attachmentDigest", digest) for digest in received.get("attachments", ())
        ]
    provenance = {
        "resourceType": "Provenance",
        "contained": [_model(turn.get("producer"))],
        "target": [{"reference": reference} for reference in targets],
        "occurredDateTime": turn["producedAt"],
        "authorization": [{"concept": {"coding": [_AI_ASSERTED]}}],
        "agent": [{"type": _AUTHOR, "role": [_AI_DEVICE], "who": {"reference": "#model"}}],
        "entity": entities,
    }
    return {key: value for key, value in provenance.items() if value != []}


def _readable_types(scopes):
    types = set()
    for scope in scopes:
        match = _SMART_SCOPE.fullmatch(scope)
        # Only read and search permissions authorize reading history.
        if match and (match[2] == "read" or set(match[2]) & {"r", "s"}):
            types.add(match[1])
    return types


def _labels_allowed(resource, allowed):
    labels = resource.get("meta", {}).get("security") or []
    return isinstance(labels, list) and all(
        isinstance(label, dict) and label.get("code") in allowed for label in labels
    )


def _about(patient, resources):
    """Yield every version of the records that were ever about one patient."""
    items = [to_item(resource) for resource in resources]
    own = {item["reference"] for item in items if item.get("subject") == patient}
    for resource, item in zip(resources, items):
        # A deletion names no subject, and a correction may name another patient. Both
        # must reach the selection, or the version they replace would stay the latest.
        if item["reference"] in own:
            yield resource


def authorize(resources, request, *, scopes, claims=None, historical_types_by_purpose=None):
    """Keep the resources allowed by both the historical policy and the current grant."""
    # The rest is left out silently, so a response never reveals that it exists.
    claims = claims or {}
    # A purpose is a FHIR token, `system|code`, compared as an exact string.
    purpose = request.get("purpose")
    if "purposes" in claims and purpose not in claims["purposes"]:
        return []
    patient = claims.get("patient")
    if patient is not None and patient != request.get("subject"):
        return []
    current = _readable_types(scopes)
    historical = None
    if historical_types_by_purpose is not None:
        historical = set(historical_types_by_purpose.get(purpose, ()))
    labels = set(claims.get("allowed_security_labels", ()))
    if patient is not None:
        resources = _about(patient, resources)
    return [
        resource
        for resource in resources
        if ("*" in current or resource["resourceType"] in current)
        and (historical is None or resource["resourceType"] in historical)
        and _labels_allowed(resource, labels)
    ]


class Records:
    """A source over FHIR R5 resource versions, serving the items a caller may read."""

    def __init__(self, resources, coverage, *, projections=None, policy=None, **grant):
        self._resources = resources
        self._coverage = coverage
        self._projections = projections
        self._policy = policy or _DEFAULT_POLICY
        self._grant = grant

    def _load(self, request):
        return self._resources, self._coverage

    def history(self, request):
        """Return the readable, projected item versions and what the source declares."""
        projection = request.get("projection")
        fields = None
        if self._projections is not None or projection is not None:
            held = (self._projections or {}).get((projection or {}).get("id"))
            # The receipt names the rule applied, so a version not held is refused, not echoed.
            if held is None or held["version"] != projection["version"]:
                raise ValueError("Unknown projection")
            fields = set(held["fields"])
        resources, coverage = self._load(request)
        if "types" in request:
            # A type outside the request must not decide whether the request is answered.
            resources = [r for r in resources if r["resourceType"] in request["types"]]
        # Copies, so a caller that edits a Snapshot does not rewrite the history.
        items = deepcopy([to_item(r) for r in authorize(resources, request, **self._grant)])
        if fields is not None:
            for item in items:
                # The envelope is read before the cut, so a projection cannot hide a time.
                item["content"] = {k: v for k, v in item["content"].items() if k in fields}
                # A file leaves with the element that held it.
                if _FILES.get(item["type"]) not in fields:
                    item.pop("attachments", None)
        declaration = {"coverage": coverage, "policy": self._policy, "profile": PROFILE}
        if projection is not None:
            declaration["projection"] = {"id": projection["id"], "version": projection["version"]}
        return items, present(declaration)

    def _held(self):
        return self._resources

    def open(self, digest):
        """Return the bytes of a file held by this source; the read decides who may get it."""
        for resource in self._held():
            files = _lift(resource)[2]
            if digest in files:
                return files[digest]
        raise LookupError("No file with this digest")


class Server(Records):
    """Read version history from a FHIR R5 server, under a declared coverage."""

    def __init__(self, base_url, coverage, *, client=None, headers=None, page_size=50, **access):
        import httpx  # Imported here so the profile works without the server extra.

        super().__init__((), coverage, **access)
        self._httpx = httpx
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

    def _load(self, request):
        coverage = self._coverage
        try:
            types = request.get("types")
            # Without explicit types the source would have to read the whole server.
            if not types or not all(isinstance(t, str) and _TYPE.fullmatch(t) for t in types):
                raise HistoryUnavailable("A history request requires explicit types")
            types = list(dict.fromkeys(types))
            if not isinstance(coverage, dict) or "asOf" not in request:
                raise HistoryUnavailable("A history request requires a cutoff and a coverage")
            # Refuse before any network call when the declaration cannot span the request.
            check_coverage(request, coverage)
            return self._fetch(coverage, types)
        except HistoryUnavailable:
            raise
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            raise HistoryUnavailable("Invalid history or coverage") from None

    def _fetch(self, coverage, types):
        if self._client is not None:
            return self._read(self._client, coverage, types)
        with self._httpx.Client() as client:
            return self._read(client, coverage, types)

    def _held(self):
        # Files are read again from the server, so a read does not depend on an earlier query.
        for kind in _FILES:
            try:
                yield from self._fetch(self._coverage, [kind])[0]
            # A type without a usable history holds no file this source can serve.
            except (HistoryUnavailable, AttributeError, KeyError, TypeError, ValueError):
                continue

    def _read(self, client, coverage, types):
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
            raise HistoryUnavailable("The source does not match the declared coverage")

        resources, cuts, states = [], [coverage["cut"]], []
        for kind in types:
            versions, cut, state = self._history(client, kind)
            resources.extend(versions)
            cuts.append(cut)
            states.append((kind, state))
        # A second look at each head shows that nothing changed while paging.
        for kind, state in states:
            self._verify_head(client, kind, state)
        return resources, {**coverage, "source": source, "cut": min(cuts, key=instant)}

    def _get(self, client, url, *, etag=None):
        headers = self._headers.copy()
        if etag is not None:
            headers["If-None-Match"] = etag
        try:
            response = client.get(url, headers=headers, follow_redirects=False)
        except self._httpx.HTTPError:
            raise HistoryUnavailable("The FHIR source could not be read") from None
        if response.status_code != 200 and not (etag is not None and response.status_code == 304):
            raise HistoryUnavailable("The FHIR source did not return its history")
        return response

    def _history_url(self, kind, count):
        return self._httpx.URL(f"{self._base}/{kind}/_history", params={"_count": count})

    def _next_url(self, current, link, path):
        url = current.join(link)
        # A page link may only lead back to this server's history.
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
    instant(cut)
    return cut


def _version(entry, kind):
    resource = entry.get("resource")
    if entry.get("request", {}).get("method") == "DELETE":
        resource_type, resource_id, history, version = entry["request"]["url"].split("/")
        if history != "_history":
            raise HistoryUnavailable("The source did not identify a deleted version")
        # A deletion has no body; this stub makes it a withdrawal at the recorded instant.
        resource = {
            "resourceType": resource_type,
            "id": resource_id,
            "status": "entered-in-error",
            "meta": {"versionId": version, "lastUpdated": entry["response"]["lastModified"]},
        }
    if (
        resource["resourceType"] != kind
        or not _ID.fullmatch(resource["id"])
        or not _VERSION.fullmatch(resource["meta"]["versionId"])
    ):
        raise HistoryUnavailable("The source did not identify a history version")
    instant(resource["meta"]["lastUpdated"])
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
