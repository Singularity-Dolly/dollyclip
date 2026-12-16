export const SITE_NAME = "Dolly Clip";
export const COMPANY_NAME = "Yves Computer Company LLC";
export const COMPANY_FORMER_NAME = "Shiori LLC";
export const COMPANY_LEGAL_EMAIL = "legal@yves.computer";
export const COMPANY_REGISTRATION_NUMBER = "10603065";
export const COMPANY_REGISTERED_ADDRESS = "8 The Green, Suite B, Dover, DE 19901, United States";
export const COMPANY_PHONE = "+1 (332) 279-1112";
export const DEFAULT_SITE_URL = "https://dollysetgo.com";
export const HOSTED_APP_URL = DEFAULT_SITE_URL;
export const GITHUB_URL = "https://github.com/Singularity-Dolly/dollyclip";
export const SOURCE_LICENSE_URL = `${GITHUB_URL}/blob/main/LICENSE`;
/** Upstream project links, required by the SupoClip license attribution (LICENSE section 6). */
export const UPSTREAM_REPO_URL = "https://github.com/FujiwaraChoki/supoclip";
export const UPSTREAM_SITE_URL = "https://www.supoclip.com";

/** MCP endpoint shown in setup snippets; self-hosters set NEXT_PUBLIC_MCP_URL. */
export function getMcpUrl() {
  const value = process.env.NEXT_PUBLIC_MCP_URL?.trim();
  if (!value) return "";
  try {
    return new URL(value).toString().replace(/\/$/, "");
  } catch {
    return "";
  }
}

export function getSiteUrl() {
  try {
    return new URL(process.env.NEXT_PUBLIC_APP_URL || DEFAULT_SITE_URL).origin;
  } catch {
    return DEFAULT_SITE_URL;
  }
}
