import { createContext, useContext, type ReactNode } from "react";

// Wait for the first config read before starting any browser polling.
export const ServerMode = createContext<boolean | null>(false);
export const useServer = () => useContext(ServerMode) !== false;

export function LaptopOnly({ children }: { children: ReactNode }) {
  return useServer() ? null : children;
}
