type Credentials = { username: string; password: string }

let pending: Credentials | undefined
let expiry: ReturnType<typeof setTimeout> | undefined

export function clearRegistrationCredentials() {
  pending = undefined
  if (expiry !== undefined) clearTimeout(expiry)
  expiry = undefined
}

export function setRegistrationCredentials(credentials: Credentials) {
  clearRegistrationCredentials()
  pending = credentials
  expiry = setTimeout(clearRegistrationCredentials, 60_000)
}

export function takeRegistrationCredentials(): Credentials | undefined {
  const credentials = pending
  clearRegistrationCredentials()
  return credentials
}
