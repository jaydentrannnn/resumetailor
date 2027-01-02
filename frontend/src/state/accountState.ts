import { createContext, useContext } from "react";
import type { Account } from "../api";

export const AccountContext = createContext<Account | null>(null);
export const useAccount = () => useContext(AccountContext);
export const SEARCH_OFF = "Job search is off for your account.";
export const MAIL_OFF = "Email checks are off for your account.";
