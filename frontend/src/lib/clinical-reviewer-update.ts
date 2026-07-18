import type { UpdateUserPayload, UserItem } from "@/lib/api";

type ClinicalReviewerUpdateDependencies = {
  updateUser: (userId: string, payload: UpdateUserPayload) => Promise<UserItem>;
  setClinicalReviewer: (
    userId: string,
    payload: { granted: boolean; reason: string },
  ) => Promise<UserItem>;
};

export async function applyClinicalReviewerUserUpdate(options: {
  userId: string;
  updatePayload: UpdateUserPayload;
  wasClinicalReviewer: boolean;
  willBeClinicalReviewer: boolean;
  reason: string;
  dependencies: ClinicalReviewerUpdateDependencies;
}): Promise<UserItem> {
  const {
    userId,
    updatePayload,
    wasClinicalReviewer,
    willBeClinicalReviewer,
    reason,
    dependencies,
  } = options;
  const reviewerChanged = wasClinicalReviewer !== willBeClinicalReviewer;

  if (reviewerChanged && !willBeClinicalReviewer) {
    // Lower privilege first. If the following profile update fails, the user
    // remains safely revoked and the revocation stays present in the audit log.
    await dependencies.setClinicalReviewer(userId, { granted: false, reason });
    return dependencies.updateUser(userId, updatePayload);
  }

  const updatedUser = await dependencies.updateUser(userId, updatePayload);
  if (!reviewerChanged) return updatedUser;

  // Raise privilege last. A failed profile update can never leave an unintended
  // clinical reviewer grant behind.
  return dependencies.setClinicalReviewer(userId, { granted: true, reason });
}
