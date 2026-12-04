/**
 * Pure state machine deciding when the ASCII sharks swim, gently fade out, or rest idle.
 *
 * Lifecycle:
 * - Agent actively running/thinking OR active non-workflow optical tool task -> 'swimming'
 * - Agent finished / idle after swimming (and fade hasn't completed yet) -> 'fading'
 * - Idle / empty canvas OR fade-out completed -> 'hidden' (0% CPU, unobstructed view)
 */

export function resolveSharkPhase({
  agentRunning = false,
  agentThinking = false,
  workflowThinking = false,
  pendingTaskCount = 0,
  prevPhase = 'hidden',
  cleared = false,
  override = null,
} = {}) {
  if (override === 'departing') return 'fading';
  if (override === 'swimming' || override === 'fading' || override === 'hidden') {
    return override;
  }
  const shouldSwim =
    Boolean(agentRunning) ||
    Boolean(agentThinking) ||
    Boolean(workflowThinking) ||
    Number(pendingTaskCount || 0) > 0;

  if (shouldSwim) return 'swimming';
  if ((prevPhase === 'swimming' || prevPhase === 'fading' || prevPhase === 'departing') && !cleared) {
    return 'fading';
  }
  return 'hidden';
}
