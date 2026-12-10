export interface EmailSample {
  label: string;
  subject: string;
  body: string;
}

export const EMAIL_SAMPLES: EmailSample[] = [
  {
    label: "Payroll",
    subject: "Where is my September payroll?",
    body: "Hi — my September salary hasn't landed in my account yet. Could you check the status? My employee ID is EMP-004.",
  },
  {
    label: "Equipment",
    subject: "New laptop for my first week",
    body: "Hi! I start next Monday and still don't have a laptop assigned. Could you organise a 14-inch MacBook Pro with the standard setup?",
  },
  {
    label: "Approvals",
    subject: "Who approves equipment purchases?",
    body: "I need to order some equipment for a new hire. Could you tell me who my manager is and who handles procurement approvals?",
  },
];
