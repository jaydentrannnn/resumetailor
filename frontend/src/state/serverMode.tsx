import { createContext, useContext, type ReactNode } from "react";
import type { AppConfig } from "../api";

// Wait for the first config read before starting any browser polling.
export const ServerMode = createContext<boolean | null>(false);
export const useServer = () => useContext(ServerMode) !== false;

/** The AI models and keys shown are a server's: this is one, or this app is connected to one. */
export const aiOnServer = (config?: AppConfig | null) => !!(config?.server || config?.home_server);

export function LaptopOnly({ children }: { children: ReactNode }) {
  return useServer() ? null : children;
}
