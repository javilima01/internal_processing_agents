import type { AgentRun, EmailMessage, StatusEvent } from "../types";
import { newId } from "../lib/id";
import { truncate } from "../lib/time";

function at(base: number, offsetSeconds: number): string {
  return new Date(base + offsetSeconds * 1000).toISOString();
}

function eventStatus(
  atTime: string,
  status: StatusEvent["status"],
  detail?: string,
): StatusEvent {
  return { id: newId("evt"), type: "status", at: atTime, status, detail };
}

function toolResult(value: unknown): string {
  return JSON.stringify(value, null, 2);
}

/** Two convincing historical runs so the console never opens empty. */
export function seedRuns(): AgentRun[] {
  const payrollStart = Date.now() - 26 * 60_000;
  const payrollEmail: EmailMessage = {
    id: "mail_demo_payroll",
    from: "marta.silva@5uai.example",
    to: "agent@5uai.example",
    subject: "Where is my September payroll?",
    body: "Hi — my September salary hasn't shown up in my account yet. My employee ID is EMP-004. Could you check what's going on?",
    createdAt: at(payrollStart, 0),
  };
  const payrollRun: AgentRun = {
    id: "run_demo_payroll",
    agent: "default",
    email: payrollEmail,
    status: "completed",
    createdAt: payrollEmail.createdAt,
    updatedAt: at(payrollStart, 36),
    events: [
      eventStatus(at(payrollStart, 6), "running", "Reading the email"),
      {
        id: "evt_demo_payroll_msg_1",
        type: "agent_message",
        at: at(payrollStart, 14),
        content:
          "On it — I'll pull up your employee profile and the September payroll record.",
      },
      {
        id: "evt_demo_payroll_tool",
        type: "tool_call",
        at: at(payrollStart, 22),
        callId: "call_demo_payroll",
        name: "get_employee_payroll",
        arguments: { employee: "EMP-004", month: "2026-09" },
        state: "ok",
        result: toolResult({
          employee: {
            id: "EMP-004",
            name: "Marta Silva",
            department: "Design",
          },
          period: "2026-09",
          status: "paid",
          pay_date: "2026-09-25",
          gross: 5400,
          net: 3537,
          currency: "EUR",
          bank_account: "****4412",
        }),
      },
      {
        id: "evt_demo_payroll_msg_2",
        type: "agent_message",
        at: at(payrollStart, 34),
        content:
          "Your September payroll was processed successfully. €5,400 gross / €3,537 net was paid on 25 September 2026 to the account ending 4412 — no action needed on your side. I've replied to your email with the payslip attached.",
        streaming: false,
      },
      eventStatus(at(payrollStart, 36), "completed", "Reply sent"),
    ],
  };

  const laptopStart = Date.now() - 3 * 60 * 60_000;
  const laptopEmail: EmailMessage = {
    id: "mail_demo_laptop",
    from: "diego.ferraz@5uai.example",
    to: "agent@5uai.example",
    subject: "New laptop for my first week",
    body: "Hi! I'm starting next Monday and still don't have a laptop assigned. Could you order a 14-inch MacBook Pro with the standard setup?",
    createdAt: at(laptopStart, 0),
  };
  const laptopRun: AgentRun = {
    id: "run_demo_laptop",
    agent: "orchestrator",
    email: laptopEmail,
    status: "stopped",
    createdAt: laptopEmail.createdAt,
    updatedAt: at(laptopStart, 42),
    events: [
      eventStatus(at(laptopStart, 6), "running", "Reading the email"),
      {
        id: "evt_demo_laptop_msg_1",
        type: "agent_message",
        at: at(laptopStart, 13),
        content:
          "Happy to help — I'll check your employee profile and the standard equipment setup.",
      },
      {
        id: "evt_demo_laptop_tool",
        type: "tool_call",
        at: at(laptopStart, 21),
        callId: "call_demo_laptop",
        name: "get_employee_info",
        arguments: { employee: "EMP-004" },
        state: "ok",
        result: toolResult({
          id: "EMP-004",
          name: "Diego Ferraz",
          department: "Engineering",
          role: "Backend Engineer",
          location: "Lisbon",
          manager: { id: "EMP-001", name: "Sofia Reis" },
        }),
      },
      {
        id: "evt_demo_laptop_redirect",
        type: "redirect",
        at: at(laptopStart, 30),
        content:
          "Before ordering, just tell me which approvals are needed — don't create anything yet.",
      },
      eventStatus(at(laptopStart, 42), "stopped", "Stopped by you"),
    ],
  };

  return [payrollRun, laptopRun];
}

export interface DemoScenario {
  intro: string;
  toolName: string;
  toolArgs: Record<string, unknown>;
  toolResult: string;
  bridge?: string;
  final: string;
}

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

const PROFILE = {
  id: "EMP-004",
  name: "Alex Morgan",
  email: "alex.morgan@5uai.example",
  department: "Design",
  role: "Product Designer",
  location: "Lisbon",
  start_date: "2025-02-03",
  manager: {
    id: "EMP-001",
    name: "Sofia Reis",
    email: "sofia.reis@5uai.example",
  },
};

/** Picks a small but realistic scenario based on the email contents. */
function planScenarioBase(email: EmailMessage): DemoScenario {
  const text = `${email.subject} ${email.body}`.toLowerCase();
  const reference = email.subject
    ? `“${truncate(email.subject, 52)}”`
    : "your email";

  const monthMatch = text.match(
    /\b(january|february|march|april|may|june|july|august|september|october|november|december)\b/,
  );
  const month = monthMatch
    ? `${MONTHS.find(
        (name) => name.toLowerCase() === monthMatch[1],
      )} 2026`
    : "September 2026";

  if (/payroll|salary|payslip|paid|payment/.test(text)) {
    return {
      intro: `Got it — ${reference}. I'll pull up your profile and the payroll record for ${month}.`,
      toolName: "get_employee_payroll",
      toolArgs: { employee: "EMP-004", month },
      toolResult: toolResult({
        employee: {
          id: "EMP-004",
          name: "Alex Morgan",
          department: "Design",
        },
        period: "2026-09",
        status: "paid",
        pay_date: "2026-09-25",
        gross: 5400,
        deductions: 1863,
        net: 3537,
        currency: "EUR",
        bank_account: "****4412",
      }),
      bridge:
        "The record shows the payment left on 25 September to the account ending 4412. I'll reply with the full breakdown.",
      final: `All set. Your ${month} payroll was paid on 25 September 2026 — €5,400 gross and €3,537 net to the account ending 4412. The delay was on the bank's side. I've replied to your email with the payslip attached.`,
    };
  }

  if (/manager|team|org|report|directory|who|approval/.test(text)) {
    return {
      intro: `Let me check that for you — ${reference} sounds like a directory question.`,
      toolName: "get_employee_info",
      toolArgs: { employee: "EMP-004" },
      toolResult: toolResult(PROFILE),
      bridge:
        "Found you in the directory. I'll include your manager and the right contact in the reply.",
      final:
        "Your manager is Sofia Reis, who leads the Design org and handles equipment approvals. For procurement questions, she can route you to the Operations team. I've replied to your email with the details.",
    };
  }

  if (/invoice|refund|expense|reimburse|receipt|purchase/.test(text)) {
    return {
      intro: `On it — ${reference}. I'll validate the expense and prepare the reimbursement.`,
      toolName: "send_invoice",
      toolArgs: {
        recipient: email.from,
        amount: 149.9,
        description: "Logitech MX Master 3S",
        currency: "EUR",
      },
      toolResult: toolResult({
        sent: true,
        simulated: true,
        invoice_id: "INV-DEMO-1042",
        recipient: { name: null, email: email.from },
        amount: 149.9,
        currency: "EUR",
        message: "Invoice INV-DEMO-1042 sent (mock delivery).",
      }),
      bridge:
        "The amount is within the expense policy, so no approval is needed. Sending the reimbursement confirmation now.",
      final:
        "Reimbursement approved and recorded. €149.90 for the Logitech MX Master 3S will land in your account within 2 business days. I've sent the invoice confirmation to your inbox.",
    };
  }

  if (/laptop|equipment|order|procurement|onboarding|start|monitor|keyboard/.test(text)) {
    return {
      intro: `Got it — ${reference}. Let me look up your profile and the standard equipment setup.`,
      toolName: "get_employee_info",
      toolArgs: { employee: "EMP-004" },
      toolResult: toolResult(PROFILE),
      bridge:
        "Your profile checks out. A 14-inch MacBook Pro is part of the standard setup, but it needs your manager's approval before ordering.",
      final:
        "I've drafted an equipment request for a 14-inch MacBook Pro with the standard setup and sent it to your manager, Sofia Reis, for approval. You'll get a reply from me as soon as it's cleared — usually within a day.",
    };
  }

  return {
    intro: `Got it — ${reference}. I'll take a look and route this to the right person.`,
    toolName: "list_employees",
    toolArgs: { department: "People" },
    toolResult: toolResult({
      department: "People",
      count: 3,
      employees: [
        {
          id: "EMP-001",
          name: "Sofia Reis",
          email: "sofia.reis@5uai.example",
          department: "Design",
          role: "Head of Design",
        },
        {
          id: "EMP-007",
          name: "Tomás Lopes",
          email: "tomas.lopes@5uai.example",
          department: "People",
          role: "People Partner",
        },
        {
          id: "EMP-012",
          name: "Inês Duarte",
          email: "ines.duarte@5uai.example",
          department: "Operations",
          role: "Office Manager",
        },
      ],
    }),
    bridge:
      "I found the right contacts. I'll summarize the next steps and reply on their behalf.",
    final:
      "I've read your email and checked the directory. The People team is the right owner for this, and I've forwarded the context to Tomás Lopes with you in copy. You'll hear back within one business day.",
  };
}

const AGENT_LEADS: Record<string, string> = {
  orchestrator: "I'll plan this request and bring in the right specialist.",
  topic: "I'll classify this request and use only the tools it needs.",
  router: "I'll pick the most suitable model for this request.",
};

/** Adds a small agent-specific preamble so the selected agent is visible. */
export function planScenario(
  email: EmailMessage,
  agentName = "default",
): DemoScenario {
  const scenario = planScenarioBase(email);
  const lead = AGENT_LEADS[agentName];
  return lead ? { ...scenario, intro: `${lead} ${scenario.intro}` } : scenario;
}
