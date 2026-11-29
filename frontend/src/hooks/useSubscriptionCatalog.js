import React from "react";
import { api } from "@/lib/api";

/** Fetch server-owned commercial terms; never manufacture a client price. */
export function useSubscriptionCatalog() {
  const [catalog, setCatalog] = React.useState(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState(null);

  const refresh = React.useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get("/subscription/catalog");
      setCatalog(data);
      setError(null);
    } catch (requestError) {
      setError(requestError);
      setCatalog(null);
    } finally {
      setLoading(false);
    }
  }, []);

  React.useEffect(() => { refresh(); }, [refresh]);
  return { catalog, loading, error, refresh };
}
