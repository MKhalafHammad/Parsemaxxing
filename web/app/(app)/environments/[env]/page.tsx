import { redirect } from "next/navigation";

export default async function EnvironmentIndex({ params }: { params: Promise<{ env: string }> }) {
  redirect(`/environments/${encodeURIComponent((await params).env)}/overview`);
}
