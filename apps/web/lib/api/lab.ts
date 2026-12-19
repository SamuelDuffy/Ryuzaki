// Lab slice: examination requests (modelled apart from the evidence they name), the lab queue,
// processing runs over the RP02 intake queue, and the case's retention policy.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type LabQueue = S["LabQueueResponse"];
export type LabQueueRow = S["LabQueueRow"];
export type LabRequestOut = S["LabRequestOut"];
export type LabRequest = S["ExaminationRequest"];
export type LabRequestCreate = S["LabRequestCreate"];
export type LabRequestUpdate = S["LabRequestUpdate"];
export type LabTransition = S["LabTransitionRequest"];
export type RequestState = LabRequest["state"];
export type RequestPriority = LabRequest["priority"];
export type RoleLabel = LabTransition["actor_role"];
export type CloseReason = NonNullable<LabTransition["reason"]>;
export type ProcessingRunOut = S["ProcessingRunOut"];
export type RunStatus = ProcessingRunOut["status"];
export type RetentionOut = S["RetentionOut"];
export type RetentionDeclare = S["RetentionDeclare"];
export type PolicyRule = RetentionDeclare["export_rule"];
export type RetentionBasis = RetentionDeclare["basis"];

const cases = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}`;
const one = (caseId: string, requestId: string) =>
  `${cases(caseId)}/lab/requests/${encodeURIComponent(requestId)}`;

export const labApi = {
  queue(includeClosed = false): Promise<LabQueue> {
    return request(
      "GET",
      `/v1/lab/queue${includeClosed ? "?include_closed=true" : ""}`,
    );
  },
  get(caseId: string, requestId: string): Promise<LabRequestOut> {
    return request("GET", one(caseId, requestId));
  },
  create(caseId: string, body: LabRequestCreate): Promise<LabRequestOut> {
    return request("POST", `${cases(caseId)}/lab/requests`, body);
  },
  update(
    caseId: string,
    requestId: string,
    body: LabRequestUpdate,
  ): Promise<LabRequestOut> {
    return request("PATCH", one(caseId, requestId), body);
  },
  transition(
    caseId: string,
    requestId: string,
    body: LabTransition,
  ): Promise<LabRequestOut> {
    return request("POST", `${one(caseId, requestId)}/transitions`, body);
  },
  startRun(
    caseId: string,
    requestId: string,
    batchId: string,
  ): Promise<LabRequestOut> {
    return request("POST", `${one(caseId, requestId)}/runs`, {
      intake_batch_id: batchId,
      actor_role: "examiner",
    });
  },
  retryRun(
    caseId: string,
    requestId: string,
    runId: string,
  ): Promise<LabRequestOut> {
    return request("POST", `${one(caseId, requestId)}/runs/${runId}/retry`, {
      actor_role: "examiner",
    });
  },
  cancelRun(
    caseId: string,
    requestId: string,
    runId: string,
  ): Promise<LabRequestOut> {
    return request("POST", `${one(caseId, requestId)}/runs/${runId}/cancel`, {
      actor_role: "examiner",
    });
  },
  retention(caseId: string): Promise<RetentionOut> {
    return request("GET", `${cases(caseId)}/retention`);
  },
  declareRetention(
    caseId: string,
    body: RetentionDeclare,
  ): Promise<RetentionOut> {
    return request("PUT", `${cases(caseId)}/retention`, body);
  },
};

export const STATE_LABEL: Record<RequestState, string> = {
  submitted: "Submitted",
  accepted: "Accepted",
  assigned: "Assigned",
  in_progress: "In progress",
  returned: "Returned",
  closed: "Closed",
};

export const PRIORITY_LABEL: Record<RequestPriority, string> = {
  urgent: "Urgent",
  high: "High",
  normal: "Normal",
  low: "Low",
};

export const ROLE_LABEL: Record<RoleLabel, string> = {
  requester: "requester",
  lab_manager: "lab manager",
  examiner: "examiner",
  custodian: "custodian",
};

export const RUN_LABEL: Record<RunStatus, string> = {
  awaiting_input: "Awaiting input",
  running: "Running",
  succeeded: "Succeeded",
  completed_with_errors: "Completed with errors",
  cancelled: "Cancelled",
  abandoned: "Abandoned",
};

export const RULE_LABEL: Record<PolicyRule, string> = {
  allow: "Allow",
  warn: "Warn, then allow once acknowledged",
  refuse: "Refuse",
};

export const BASIS_LABEL: Record<RetentionBasis, string> = {
  statutory: "Statutory",
  court_order: "Court order",
  agency_policy: "Agency policy",
  consent: "Consent",
  other: "Other",
};

/** One action a request offers in its state, with the role label it is recorded under. */
export type LabAction = {
  key: string;
  label: string;
  to: RequestState;
  role: RoleLabel;
  reason?: CloseReason;
  needsAssignee?: boolean;
};

/** The steps offered from each state (the API checks them again: ryuzaki_core.lab). */
export function actionsFor(state: RequestState): LabAction[] {
  const decline: LabAction = {
    key: "decline",
    label: "Decline",
    to: "closed",
    role: "lab_manager",
    reason: "declined",
  };
  const withdraw: LabAction = {
    key: "withdraw",
    label: "Withdraw",
    to: "closed",
    role: "requester",
    reason: "withdrawn",
  };
  switch (state) {
    case "submitted":
      return [
        { key: "accept", label: "Accept", to: "accepted", role: "lab_manager" },
        decline,
        withdraw,
      ];
    case "accepted":
      return [
        {
          key: "assign",
          label: "Assign",
          to: "assigned",
          role: "lab_manager",
          needsAssignee: true,
        },
        decline,
        withdraw,
      ];
    case "assigned":
      return [
        {
          key: "start",
          label: "Start examination",
          to: "in_progress",
          role: "examiner",
        },
        {
          key: "reassign",
          label: "Reassign",
          to: "assigned",
          role: "lab_manager",
          needsAssignee: true,
        },
        {
          key: "unassign",
          label: "Unassign",
          to: "accepted",
          role: "lab_manager",
        },
      ];
    case "in_progress":
      return [
        {
          key: "return",
          label: "Return results",
          to: "returned",
          role: "examiner",
        },
      ];
    case "returned":
      return [
        {
          key: "close",
          label: "Close as completed",
          to: "closed",
          role: "lab_manager",
          reason: "completed",
        },
        {
          key: "sendback",
          label: "Send back for more work",
          to: "in_progress",
          role: "requester",
        },
      ];
    case "closed":
      return [];
  }
}

/** "Due in 3 days", "Due today", "2 days overdue"; empty without a due date. */
export function dueText(
  days: number | null | undefined,
  overdue: boolean,
): string {
  if (days === null || days === undefined) return "";
  if (overdue) return `${-days} day${days === -1 ? "" : "s"} overdue`;
  if (days === 0) return "Due today";
  if (days < 0) return `Was due ${-days} day${days === -1 ? "" : "s"} ago`;
  return `Due in ${days} day${days === 1 ? "" : "s"}`;
}
