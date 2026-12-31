import binding from "./binding.cjs";

export const { Callback, Client, Login, ErrorCode, readCookie, validateRun } =
  binding;

/** A getter on the caught value can throw, and that value is not an SDK error. */
export function isSdkError(value) {
  try {
    return binding.isSdkError(value);
  } catch {
    return false;
  }
}
