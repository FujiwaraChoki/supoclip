import { getSiteUrl } from "@/lib/site";
import { fetchBackend } from "@/server/backend-api";
import type { createTeamInvitation, resendTeamInvitation } from "@/server/teams";

type Invitation = Awaited<ReturnType<typeof createTeamInvitation | typeof resendTeamInvitation>>;

// The invitation is already saved. Always return the link so it can be shared manually.
export async function sendInviteEmail(userId: string, { team, invitation, rawToken }: Invitation) {
  const inviteUrl = `${getSiteUrl()}/invite/${encodeURIComponent(rawToken)}`;
  let emailSent = false;
  try {
    const response = await fetchBackend("/teams/invite-email", {
      method: "POST",
      userId,
      teamId: team.id,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        team_id: team.id,
        recipient_email: invitation.email,
        team_name: team.name,
        role: invitation.role,
        invite_url: inviteUrl,
      }),
      cache: "no-store",
    });
    emailSent = response.ok && (await response.json())?.status === "ok";
  } catch (error) {
    console.warn("Team invitation email delivery failed", error);
  }
  return { inviteUrl, emailSent };
}
