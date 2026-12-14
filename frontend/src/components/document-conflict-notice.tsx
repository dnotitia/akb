import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

interface DocumentConflictNoticeProps {
  /** Where the current server version can be read without leaving the draft. */
  latestHref: string;
  /** The draft changed the body, so saving it replaces the server's body. */
  replacesBody: boolean;
  rebasing: boolean;
  /** A save is in flight; its result decides whether this notice still applies. */
  disabled?: boolean;
  onRebase: () => void;
}

export function DocumentConflictNotice({
  latestHref,
  replacesBody,
  rebasing,
  disabled = false,
  onRebase,
}: DocumentConflictNoticeProps) {
  return (
    <Alert variant="warning" title="This document changed on the server" className="mt-4">
      <p>
        Someone else saved this document while you were editing. Your draft is still here and was not saved.
      </p>
      {replacesBody && (
        <p className="mt-1 font-medium">
          Your draft changes the body, so saving it will replace the body now on the server. Check the latest version first.
        </p>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="default"
          size="sm"
          className="shrink-0 focus-ring-instant"
          onClick={onRebase}
          disabled={rebasing || disabled}
          loading={rebasing}
        >
          Apply draft to latest
        </Button>
        <Button variant="outline" size="sm" className="shrink-0 focus-ring-instant" asChild>
          <a href={latestHref} target="_blank" rel="noopener noreferrer">
            Open latest version <span className="text-xs">(opens in a new tab)</span>
          </a>
        </Button>
      </div>
    </Alert>
  );
}
