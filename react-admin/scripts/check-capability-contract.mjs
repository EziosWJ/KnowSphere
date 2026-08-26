import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const scriptDirectory = path.dirname(fileURLToPath(import.meta.url));
const repositoryRoot = path.resolve(scriptDirectory, "../..");

function readJson(relativePath) {
  const absolutePath = path.join(repositoryRoot, relativePath);
  return JSON.parse(fs.readFileSync(absolutePath, "utf8"));
}

const ragContract = readJson("knowsphere-rag/docs/openapi.json");
const goContract = readJson("base-go-api/docs/swagger.json");
const frontendTypes = fs.readFileSync(
  path.join(
    repositoryRoot,
    "react-admin/src/types/generated/rag-capabilities.ts",
  ),
  "utf8",
);
const errors = [];

function schema(document, name) {
  const value = document.components?.schemas?.[name];
  if (!value) errors.push(`missing RAG schema ${name}`);
  return value ?? {};
}

function definition(document, name) {
  const value = document.definitions?.[name];
  if (!value) errors.push(`missing Go Swagger definition ${name}`);
  return value ?? {};
}

function refName(ref) {
  return typeof ref === "string" ? ref.split("/").at(-1) : undefined;
}

function exactKeys(actual, expected, label) {
  const actualKeys = Object.keys(actual ?? {}).sort();
  const expectedKeys = [...expected].sort();
  if (JSON.stringify(actualKeys) !== JSON.stringify(expectedKeys)) {
    errors.push(`${label} = ${actualKeys.join(",")} (want ${expectedKeys.join(",")})`);
  }
}

function operation(document, route, method, label) {
  const value = document.paths?.[route]?.[method];
  if (!value) errors.push(`missing ${label} operation ${method.toUpperCase()} ${route}`);
  return value ?? {};
}

function bodyRef(operationValue, label) {
  const parameter = operationValue.parameters?.find((item) => item.in === "body");
  const ref = refName(parameter?.schema?.$ref);
  if (!ref) errors.push(`${label} must declare a concrete body schema`);
  return ref;
}

function responseRef(operationValue, status, label) {
  const ref = refName(operationValue.responses?.[status]?.schema?.$ref);
  if (!ref) errors.push(`${label} must declare a concrete ${status} response schema`);
  return ref;
}

function expectRef(actual, expected, label) {
  if (actual !== expected) {
    errors.push(`${label} = ${actual ?? "none"} (want ${expected})`);
  }
}

function requireProperties(value, expected, label) {
  for (const property of expected) {
    if (!value?.properties?.[property]) errors.push(`${label} is missing ${property}`);
  }
}

function exactEnum(value, expected, label) {
  const actual = value?.enum ?? [];
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    errors.push(`${label} = ${actual.join(",")} (want ${expected.join(",")})`);
  }
}

function ragSchema(name) {
  const value = ragContract.components?.schemas?.[name];
  if (!value) errors.push(`missing RAG schema ${name}`);
  return value ?? {};
}

function checkCrossServiceContract() {
  const kbCollection = operation(
    goContract,
    "/api/v1/knowledge-bases",
    "post",
    "Go knowledge-base create",
  );
  const kbCreateRequestName = bodyRef(kbCollection, "Go knowledge-base create request");
  expectRef(
    kbCreateRequestName,
    "knowledgebase.createRequest",
    "Go knowledge-base create request",
  );
  exactKeys(
    definition(goContract, kbCreateRequestName).properties,
    ["name", "description"],
    "Go knowledge-base create fields",
  );
  expectRef(
    responseRef(kbCollection, "201", "Go knowledge-base create"),
    "knowledgebase.knowledgeBaseResponseEnvelope",
    "Go knowledge-base create response",
  );

  const kbUpdate = operation(
    goContract,
    "/api/v1/knowledge-bases/{knowledgeBaseID}",
    "put",
    "Go knowledge-base update",
  );
  const kbUpdateRequestName = bodyRef(kbUpdate, "Go knowledge-base update request");
  expectRef(
    kbUpdateRequestName,
    "knowledgebase.updateRequest",
    "Go knowledge-base update request",
  );
  const kbUpdateRequest = definition(goContract, kbUpdateRequestName);
  exactKeys(
    kbUpdateRequest.properties,
    ["name", "description"],
    "Go knowledge-base update fields",
  );
  if (Object.keys(kbUpdateRequest.properties ?? {}).some((key) => /profile|embedding|index/i.test(key))) {
    errors.push("Go knowledge-base ordinary update must not expose profile, embedding, or index fields");
  }
  expectRef(
    responseRef(kbUpdate, "200", "Go knowledge-base update"),
    "knowledgebase.knowledgeBaseResponseEnvelope",
    "Go knowledge-base update response",
  );

  const kbResponse = definition(goContract, "knowledgebase.KnowledgeBase");
  requireProperties(
    kbResponse,
    ["knowledgeBaseId", "name", "description", "status", "syncStatus", "ragProfileId", "ragProfileVersion"],
    "Go knowledge-base response",
  );
  exactEnum(kbResponse.properties?.status, ["active", "deleted"], "Go knowledge-base status");
  exactEnum(
    kbResponse.properties?.syncStatus,
    ["pending", "succeeded", "failed"],
    "Go knowledge-base sync status",
  );

  const documentCollection = operation(
    goContract,
    "/api/v1/knowledge-bases/{knowledgeBaseID}/documents",
    "post",
    "Go document create",
  );
  if (!documentCollection.parameters?.some((item) => item.in === "formData" && item.name === "file")) {
    errors.push("Go document create must keep the file form field");
  }
  if (!documentCollection.parameters?.some((item) => item.in === "header" && item.name === "Idempotency-Key")) {
    errors.push("Go document create must keep Idempotency-Key");
  }
  expectRef(
    responseRef(documentCollection, "201", "Go document create"),
    "knowledgedocument.documentResponseEnvelope",
    "Go document create response",
  );

  const documentDetail = operation(
    goContract,
    "/api/v1/knowledge-bases/{knowledgeBaseID}/documents/{documentID}",
    "get",
    "Go document detail",
  );
  expectRef(
    responseRef(documentDetail, "200", "Go document detail"),
    "knowledgedocument.documentResponseEnvelope",
    "Go document detail response",
  );
  const documentDelete = operation(
    goContract,
    "/api/v1/knowledge-bases/{knowledgeBaseID}/documents/{documentID}",
    "delete",
    "Go document delete",
  );
  if (!documentDelete.responses?.["204"]) errors.push("Go document delete must remain a 204 command");
  const documentResponse = definition(goContract, "knowledgedocument.Document");
  requireProperties(
    documentResponse,
    ["documentId", "knowledgeBaseId", "status", "indexStatus", "ragJobId", "syncErrorCode", "syncErrorStage"],
    "Go document response",
  );
  exactEnum(
    documentResponse.properties?.status,
    ["active", "deleting", "deleted"],
    "Go document lifecycle status",
  );
  exactEnum(
    documentResponse.properties?.indexStatus,
    ["pending", "queued", "running", "succeeded", "failed"],
    "Go document index status",
  );

  const trial = operation(
    goContract,
    "/api/v1/knowledge-bases/chat",
    "post",
    "Go non-stream trial",
  );
  expectRef(
    bodyRef(trial, "Go non-stream trial request"),
    "knowledgebase.trialRequest",
    "Go non-stream trial request",
  );
  expectRef(
    responseRef(trial, "200", "Go non-stream trial"),
    "knowledgebase.trialResponseEnvelope",
    "Go non-stream trial response",
  );
  const trialResult = definition(goContract, "knowledgebase.TrialResult");
  requireProperties(
    trialResult,
    ["requestId", "status", "answer", "citations", "degraded", "timingMs"],
    "Go trial result",
  );
  exactEnum(trialResult.properties?.status, ["answered", "insufficient"], "Go trial status");
  for (const status of ["400", "401", "403", "422", "502", "504"]) {
    expectRef(
      responseRef(trial, status, "Go non-stream trial error"),
      "knowledgebase.trialErrorEnvelope",
      `Go trial ${status} error`,
    );
  }
  const trialErrorEnvelope = definition(goContract, "knowledgebase.trialErrorEnvelope");
  expectRef(
    refName(trialErrorEnvelope.properties?.data?.$ref),
    "knowledgebase.trialErrorDetail",
    "Go trial error data",
  );
  requireProperties(
    definition(goContract, "knowledgebase.trialErrorDetail"),
    ["code", "stage", "retryable", "requestId"],
    "Go trial error detail",
  );

  const ragChat = operation(ragContract, "/v1/chat", "post", "RAG chat");
  expectRef(
    refName(ragChat.requestBody?.content?.["application/json"]?.schema?.$ref),
    "ChatRequest",
    "RAG chat request",
  );
  expectRef(
    refName(ragChat.responses?.["200"]?.content?.["application/json"]?.schema?.$ref),
    "ChatResponse",
    "RAG chat response",
  );
  for (const status of ["401", "422", "503"]) {
    expectRef(
      refName(ragChat.responses?.[status]?.content?.["application/json"]?.schema?.$ref),
      "ApiErrorEnvelope",
      `RAG chat ${status} error`,
    );
  }
  requireProperties(
    ragSchema("ChatResponse"),
    ["request_id", "status", "answer", "citations", "reranker_degraded", "finish_reason"],
    "RAG chat response",
  );
  requireProperties(
    ragSchema("ApiErrorBody"),
    ["code", "message", "stage", "retryable", "details"],
    "RAG error body",
  );
  const ragDocument = operation(
    ragContract,
    "/v1/knowledge-bases/{knowledge_base_id}/documents/{document_id}",
    "get",
    "RAG document detail",
  );
  expectRef(
    refName(ragDocument.responses?.["200"]?.content?.["application/json"]?.schema?.$ref),
    "DocumentResponse",
    "RAG document detail response",
  );
  exactEnum(
    ragSchema("DocumentResponse").properties?.status,
    ["queued", "running", "succeeded", "failed"],
    "RAG document status",
  );
}

checkCrossServiceContract();

const ragCapabilitySet = schema(ragContract, "CapabilitySetResponse");
const ragCapabilityStatus = schema(ragContract, "CapabilityStatusResponse");
const ragKeys = Object.keys(ragCapabilitySet.properties ?? {});
const ragStates = ragCapabilityStatus.properties?.status?.enum ?? [];
const ragMissingFields =
  ragCapabilityStatus.properties?.missing?.anyOf?.[0]?.items?.enum ?? [];

if (ragKeys.length !== 5) {
  errors.push(`RAG capability set must expose five capabilities, got ${ragKeys.length}`);
}
if (ragCapabilitySet.additionalProperties !== false) {
  errors.push("RAG capability set must reject unknown capability keys");
}
if (ragCapabilityStatus.additionalProperties !== false) {
  errors.push("RAG capability status must reject unknown fields");
}

const goOperation = goContract.paths?.["/api/v1/rag/capabilities"]?.get;
const goEnvelopeName = refName(goOperation?.responses?.["200"]?.schema?.$ref);
const goEnvelope = definition(goContract, goEnvelopeName);
const goDataName = refName(goEnvelope.properties?.data?.$ref);
const goReport = definition(goContract, goDataName);
const goSetName = refName(goReport.properties?.capabilities?.$ref);
const goSet = definition(goContract, goSetName);

if (goEnvelopeName !== "capability.capabilityEnvelope") {
  errors.push(`Go capability response must use concrete envelope, got ${goEnvelopeName ?? "none"}`);
}
if (goDataName !== "capability.Report") {
  errors.push(`Go capability envelope data must be capability.Report, got ${goDataName ?? "none"}`);
}
if (goSetName !== "capability.CapabilitySet") {
  errors.push(`Go capability report must use capability.CapabilitySet, got ${goSetName ?? "none"}`);
}
exactKeys(goSet.properties, ragKeys, "Go capability set properties");

const keyBlock = frontendTypes.match(
  /export const RAG_CAPABILITY_KEYS\s*=\s*\[(.*?)\]\s+as const;/s,
);
const frontendKeys = [...(keyBlock?.[1]?.matchAll(/"([^"]+)"/g) ?? [])].map(
  (match) => match[1],
);
if (!keyBlock) errors.push("frontend capability key constant is missing");
exactKeys(
  Object.fromEntries(frontendKeys.map((key) => [key, true])),
  ragKeys,
  "frontend capability keys",
);

function unionValues(typeName) {
  const match = frontendTypes.match(
    new RegExp(`export type ${typeName}\\s*=\\s*([^;]+);`, "s"),
  );
  return [...(match?.[1]?.matchAll(/"([^"]+)"/g) ?? [])].map(
    (value) => value[1],
  );
}

exactKeys(
  Object.fromEntries(unionValues("RagCapabilityState").map((value) => [value, true])),
  ragStates,
  "frontend capability states",
);
exactKeys(
  Object.fromEntries(
    unionValues("RagCapabilityMissingField").map((value) => [value, true]),
  ),
  ragMissingFields,
  "frontend capability missing fields",
);

const frontendSetMatch = frontendTypes.match(
  /export type RagCapabilitySet\s*=\s*\{(.*?)\};/s,
);
const frontendSetKeys = [
  ...(frontendSetMatch?.[1]?.matchAll(/^\s*([a-z_]+):/gm) ?? []),
].map((match) => match[1]);
if (!frontendSetMatch) errors.push("frontend RagCapabilitySet is missing");
exactKeys(
  Object.fromEntries(frontendSetKeys.map((key) => [key, true])),
  ragKeys,
  "frontend capability set properties",
);

const frontendStatusMatch = frontendTypes.match(
  /export type RagCapabilityStatus\s*=\s*\{(.*?)\};/s,
);
const frontendStatusKeys = [
  ...(frontendStatusMatch?.[1]?.matchAll(/^\s*([a-z_]+)\??:/gm) ?? []),
].map((match) => match[1]);
if (!frontendStatusMatch) errors.push("frontend RagCapabilityStatus is missing");
exactKeys(
  Object.fromEntries(frontendStatusKeys.map((key) => [key, true])),
  Object.keys(ragCapabilityStatus.properties ?? {}),
  "frontend capability status properties",
);

if (errors.length > 0) {
  console.error("Cross-service contract drift detected:");
  for (const error of errors) console.error(`- ${error}`);
  process.exitCode = 1;
} else {
  console.log("Cross-service contract OK: RAG OpenAPI → Go Swagger → React boundary");
}
