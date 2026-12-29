import { expect, it } from "vitest";
import { useNativeLogin } from "./nativeAuth";

it("opens local login by default and preserves only explicit fallback and callbacks", () => {
  expect(useNativeLogin({pathname: "/", hash: ""})).toBe(true);
  expect(useNativeLogin({pathname: "/native-login", hash: ""})).toBe(true);
  expect(useNativeLogin({pathname: "/legacy-login", hash: ""})).toBe(false);
  expect(useNativeLogin({pathname: "/", hash: "#state=a&code=b"})).toBe(false);
  expect(useNativeLogin({pathname: "/", hash: "#error=denied&state=a"})).toBe(false);
});
