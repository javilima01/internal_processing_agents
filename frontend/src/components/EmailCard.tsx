import type { EmailMessage } from "../types";
import { clock } from "../lib/time";
import { ArrowRightIcon, MailIcon } from "./icons";

export function EmailCard({ email }: { email: EmailMessage }) {
  return (
    <article className="email-card">
      <div className="email-head">
        <span className="email-badge">
          <MailIcon size={13} />
          Email received
        </span>
        <span className="email-time">{clock(email.createdAt)}</span>
      </div>
      <h2 className="email-subject">{email.subject || "(no subject)"}</h2>
      <div className="email-route">
        <span title={email.from}>{email.from}</span>
        <ArrowRightIcon size={12} />
        <span title={email.to}>{email.to}</span>
      </div>
      {email.body ? <p className="email-body">{email.body}</p> : null}
    </article>
  );
}
