"use client";

import { createContext, useContext, useEffect } from "react";
import { usePathname } from "next/navigation";
import type { Page, Pet } from "./types";
import { useApi } from "./useApi";

type PetState = {
  /** 아직 등록하지 않았으면 null */
  pet: Pet | null;
  loading: boolean;
  error: string;
  reload: () => Promise<void>;
  /** 읽지 않은 알림 수 (API-092) */
  unread: number;
  reloadUnread: () => Promise<void>;
};

const Ctx = createContext<PetState | null>(null);

/** 등록한 반려동물과 읽지 않은 알림 수를 여러 화면이 함께 쓴다 (API-016, API-092) */
export function PetProvider({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const pets = useApi<Page<Pet>>("/pets");
  const unread = useApi<{ count: number }>("/notifications/unread-count");
  const { reload: reloadUnread } = unread;

  useEffect(() => {
    void reloadUnread();
  }, [path, reloadUnread]);

  const value: PetState = {
    pet: pets.data?.items[0] ?? null,
    loading: pets.loading,
    error: pets.data ? "" : pets.error,
    reload: pets.reload,
    unread: unread.data?.count ?? 0,
    reloadUnread,
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function usePetState() {
  const state = useContext(Ctx);
  if (!state) throw new Error("PetProvider 안에서만 쓸 수 있어요.");
  return state;
}

/** 등록된 반려동물. AppShell이 미등록 상태를 먼저 걸러 주는 화면에서만 쓴다. */
export function usePet(): Pet {
  const { pet } = usePetState();
  if (!pet) throw new Error("등록된 반려동물이 없어요.");
  return pet;
}
