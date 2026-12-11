export const cancellationReasonLimit = 500;

export function cancellationUpdate(reason?: string) {
  return {
    cancel_at_period_end: true,
    ...(reason && {
      cancellation_details: { feedback: "other" as const, comment: reason },
    }),
  };
}
