-- Migration: Add standardized response_status column to public."call"
-- and backfill existing records from free-text feedback for consistency.

ALTER TABLE public."call"
    ADD COLUMN IF NOT EXISTS response_status TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'call_response_status_check'
          AND conrelid = 'public."call"'::regclass
    ) THEN
        ALTER TABLE public."call"
            ADD CONSTRAINT call_response_status_check
            CHECK (
                response_status IS NULL OR response_status IN (
                    'NOT RECEIVE',
                    'CALL BACK',
                    'DETAIL NOT SHARE',
                    'EPIC ID NEEDED',
                    'INVALID NUMBER',
                    'WRONG NUMBER',
                    'VERIFIED',
                    'NOT INTERESTED'
                )
            );
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_call_response_status
    ON public."call" (response_status)
    WHERE response_status IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_call_sid_created_at
    ON public."call" (sid, created_at DESC, cid DESC);

-- Backfill existing call records from free-text feedback where response_status is NULL
UPDATE public."call"
SET response_status = CASE
    WHEN feedback ~* '\m(wrong\s*(no|num|number)?|worng\s*(no|num|number)?|worg\s*(no|num|number)?|galat\s*(no|number)?)\M'
        THEN 'WRONG NUMBER'
    WHEN feedback ~* '\m(invalid\s*(no|num|number)?|not\s*in\s*use|does\s*not\s*exist|out\s*of\s*service|incoming\s*(not|n/a|off|band))\M'
        THEN 'INVALID NUMBER'
    WHEN feedback ~* '\m(epic|voter\s*id).*(need|nedd|nedeed|needed|nedded|not\s*rec|not\s*avail|nhi|nahi|miss|pending|kho\s*gya)'
      OR feedback ~* '\mepic\s+is\s+not\s+receive'
        THEN 'EPIC ID NEEDED'
    WHEN feedback ~* '\m(detail|detale|details|info).*(not\s*shar|nhi\s*bata|nahi\s*bata|refus|deny)'
        THEN 'DETAIL NOT SHARE'
    WHEN feedback ~* '\m(not\s*interest|not\s*intrest|no\s*interest|not\s*intrested|not\s*interested)'
        THEN 'NOT INTERESTED'
    WHEN feedback ~* '\m(call\s*back|callback|call\s*later|baad\s*me|thodi\s*der)\M'
        THEN 'CALL BACK'
    WHEN feedback ~* '\m(not\s*rec(e|i|ei|ie)+v(e|ed|d)?|not\s*pick|no\s*resp|didn.?t\s*pick|ringing|switch\s*off)\M'
        THEN 'NOT RECEIVE'
    WHEN feedback ~* '\mverified\M'
        THEN 'VERIFIED'
    ELSE NULL
END
WHERE response_status IS NULL
  AND feedback IS NOT NULL
  AND trim(feedback) <> '';
