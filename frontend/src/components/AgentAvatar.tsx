import { BotIcon } from "./icons";

export function AgentAvatar({ size = "md" }: { size?: "sm" | "md" }) {
  return (
    <span className={`agent-avatar is-${size}`} aria-hidden="true">
      <BotIcon size={size === "sm" ? 15 : 17} />
    </span>
  );
}
