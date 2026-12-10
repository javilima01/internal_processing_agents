import { EMAIL_SAMPLES, type EmailSample } from "../lib/samples";
import { ArrowRightIcon, BotIcon } from "./icons";

interface EmptyStateProps {
  initializing: boolean;
  onUseSample: (sample: EmailSample) => void;
}

export function EmptyState({ initializing, onUseSample }: EmptyStateProps) {
  return (
    <div className="empty-state">
      <div className="empty-orb" aria-hidden="true">
        <span className="empty-orb-ring" />
        <span className="empty-orb-core">
          <BotIcon size={30} />
        </span>
      </div>

      <h2>Your inbox has an agent.</h2>
      <p>
        Choose which agent handles the email, watch it work step by step, and
        redirect it mid-run whenever it drifts. Stop it at any time.
      </p>

      <div className="sample-grid">
        {EMAIL_SAMPLES.map((sample) => (
          <button
            key={sample.label}
            type="button"
            className="sample-card"
            onClick={() => onUseSample(sample)}
          >
            <span className="sample-label">{sample.label}</span>
            <span className="sample-subject">{sample.subject}</span>
            <span className="sample-body">{sample.body}</span>
            <span className="sample-cta">
              Use this email
              <ArrowRightIcon size={12} />
            </span>
          </button>
        ))}
      </div>

      {initializing ? (
        <p className="empty-connecting">
          <span className="spinner" aria-hidden="true" />
          Connecting to the agent…
        </p>
      ) : (
        <p className="empty-hint">
          Pick a sample to fill the composer, choose an agent, or write your
          own email below.
        </p>
      )}
    </div>
  );
}
