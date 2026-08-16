'use client'
import React from 'react'
import { Form, Formik } from 'formik'
import * as Yup from 'yup'
import {
  updateOrganization,
  updateOrganizationPublication,
  updateOrgFooterTextConfig,
  updateOrgDefaultLanguageConfig,
} from '@services/settings/org'
import { AVAILABLE_LANGUAGES } from '@/lib/languages'
import { revalidateTags } from '@services/utils/ts/requests'
import { useRouter } from 'next/navigation'
import { useOrg } from '@components/Contexts/OrgContext'
import { useLHSession } from '@components/Contexts/LHSessionContext'
import { toast } from 'react-hot-toast'
import { Input } from "@components/ui/input"
import { Textarea } from "@components/ui/textarea"
import { Button } from "@components/ui/button"
import { Label } from "@components/ui/label"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@components/ui/select"
import { useQueryClient } from '@tanstack/react-query'
import { queryKeys } from '@/lib/query/keys'
import { useTranslation } from 'react-i18next'
import { useLHAnalytics, AnalyticsEvent } from '@services/analytics'
import ConfirmationModal from '@components/Objects/StyledElements/ConfirmationModal/ConfirmationModal'
import { Globe2, GlobeLock, Loader2 } from 'lucide-react'

const ORG_LABELS = [
  { value: 'languages', label: '🌐 Languages' },
  { value: 'business', label: '💰 Business' },
  { value: 'ecommerce', label: '🛍 E-commerce' },
  { value: 'gaming', label: '🎮 Gaming' },
  { value: 'music', label: '🎸 Music' },
  { value: 'sports', label: '⚽ Sports' },
  { value: 'cars', label: '🚗 Cars' },
  { value: 'sales_marketing', label: '🚀 Sales & Marketing' },
  { value: 'tech', label: '💻 Tech' },
  { value: 'photo_video', label: '📸 Photo & Video' },
  { value: 'pets', label: '🐕 Pets' },
  { value: 'personal_development', label: '📚 Personal Development' },
  { value: 'real_estate', label: '🏠 Real Estate' },
  { value: 'beauty_fashion', label: '👠 Beauty & Fashion' },
  { value: 'travel', label: '✈️ Travel' },
  { value: 'productivity', label: '⏳ Productivity' },
  { value: 'health_fitness', label: '🍎 Health & Fitness' },
  { value: 'finance', label: '📈 Finance' },
  { value: 'arts_crafts', label: '🎨 Arts & Crafts' },
  { value: 'education', label: '📚 Education' },
  { value: 'stem', label: '🔬 STEM' },
  { value: 'humanities', label: '📖 Humanities' },
  { value: 'professional_skills', label: '💼 Professional Skills' },
  { value: 'digital_skills', label: '💻 Digital Skills' },
  { value: 'creative_arts', label: '🎨 Creative Arts' },
  { value: 'social_sciences', label: '🌍 Social Sciences' },
  { value: 'test_prep', label: '✍️ Test Preparation' },
  { value: 'vocational', label: '🔧 Vocational Training' },
  { value: 'early_education', label: '🎯 Early Education' },
] as const

const validationSchema = Yup.object().shape({
  name: Yup.string()
    .required('Name is required')
    .max(60, 'Organization name must be 60 characters or less'),
  description: Yup.string()
    .required('Short description is required')
    .max(100, 'Short description must be 100 characters or less'),
  about: Yup.string()
    .optional()
    .max(400, 'About text must be 400 characters or less'),
  label: Yup.string().required('Organization label is required'),
})

interface OrganizationValues {
  name: string
  description: string
  about: string
  label: string
}

const OrgEditGeneral: React.FC = () => {
  const { t } = useTranslation()
  const _router = useRouter()
  const session = useLHSession() as any
  const access_token = session?.data?.tokens?.access_token
  const org = useOrg() as any
  const queryClient = useQueryClient()
  const { track } = useLHAnalytics('dashboard')
  const [isExploreEnabled, setIsExploreEnabled] = React.useState(Boolean(org?.explore))
  const [isExploreSaving, setIsExploreSaving] = React.useState(false)

  React.useEffect(() => {
    setIsExploreEnabled(Boolean(org?.explore))
  }, [org?.explore])

  // Footer text state
  const [footerText, setFooterText] = React.useState<string>(org?.config?.config?.customization?.general?.footer_text || org?.config?.config?.general?.footer_text || '')
  const [_isFooterSaving, _setIsFooterSaving] = React.useState(false)

  // Default language state
  const [defaultLanguage, setDefaultLanguage] = React.useState<string>(
    org?.config?.config?.customization?.general?.default_language ||
    org?.config?.config?.general?.default_language ||
    'en'
  )

  const initialValues: OrganizationValues = {
    name: org?.name,
    description: org?.description || '',
    about: org?.about || '',
    label: org?.label || '',
  }

  const updateMarketplaceDiscovery = async () => {
    if (isExploreSaving) return
    const nextValue = !isExploreEnabled
    setIsExploreSaving(true)
    const loadingToast = toast.loading(
      nextValue
        ? t('dashboard.organization.settings.discovery.enabling', { defaultValue: 'Enabling marketplace discovery…' })
        : t('dashboard.organization.settings.discovery.disabling', { defaultValue: 'Disabling marketplace discovery…' })
    )
    try {
      await updateOrganizationPublication(org.id, nextValue, access_token)
      setIsExploreEnabled(nextValue)
      await revalidateTags(['organizations'], org.slug)
      queryClient.invalidateQueries({ queryKey: queryKeys.org.detail(org.slug) })
      toast.success(
        nextValue
          ? t('dashboard.organization.settings.discovery.enabled', { defaultValue: 'Marketplace discovery enabled' })
          : t('dashboard.organization.settings.discovery.disabled', { defaultValue: 'Marketplace discovery disabled' }),
        { id: loadingToast }
      )
    } catch (_err) {
      toast.error(
        t('dashboard.organization.settings.discovery.error', { defaultValue: 'Failed to update marketplace discovery' }),
        { id: loadingToast }
      )
    } finally {
      setIsExploreSaving(false)
    }
  }

  const updateOrg = async (values: OrganizationValues) => {
    const loadingToast = toast.loading(t('dashboard.organization.settings.updating'))
    try {
      await updateOrganization(org.id, values, access_token)
      // Also save footer text
      await updateOrgFooterTextConfig(org.id, footerText, access_token)
      // Save default language
      await updateOrgDefaultLanguageConfig(org.id, defaultLanguage, access_token)
      await revalidateTags(['organizations'], org.slug)
      queryClient.invalidateQueries({ queryKey: queryKeys.org.detail(org.slug) })
      track(AnalyticsEvent.OrgGeneralSettingsUpdated, { default_language: defaultLanguage })
      toast.success(t('dashboard.organization.settings.update_success'), { id: loadingToast })
    } catch (_err) {
      toast.error(t('dashboard.organization.settings.update_error'), { id: loadingToast })
    }
  }

  return (
    <div className="sm:mx-10 mx-0 bg-white rounded-xl nice-shadow ">
      <Formik
        enableReinitialize
        initialValues={initialValues}
        validationSchema={validationSchema}
        onSubmit={(values, { setSubmitting }) => {
          setTimeout(() => {
            setSubmitting(false)
            updateOrg(values)
          }, 400)
        }}
      >
        {({ isSubmitting, values, handleChange, errors, touched, setFieldValue }) => (
          <Form>
            <div className="flex flex-col gap-0">
              <div className="flex flex-col bg-gray-50 -space-y-1 px-5 py-3 mx-3 my-3 rounded-md">
                <h1 className="font-bold text-xl text-gray-800">
                  {t('dashboard.organization.settings.title')}
                </h1>
                <h2 className="text-gray-500 text-md">
                  {t('dashboard.organization.settings.subtitle')}
                </h2>
              </div>

              <section className="mx-5 mt-2 rounded-xl border border-gray-200 bg-gray-50 p-4 sm:p-5" aria-labelledby="marketplace-discovery-title">
                <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
                  <div className="flex min-w-0 gap-3">
                    <div className={`mt-0.5 rounded-lg p-2 ${isExploreEnabled ? 'bg-blue-100 text-blue-700' : 'bg-gray-200 text-gray-600'}`}>
                      {isExploreEnabled ? <Globe2 size={20} /> : <GlobeLock size={20} />}
                    </div>
                    <div>
                      <h2 id="marketplace-discovery-title" className="font-bold text-gray-900">
                        {t('dashboard.organization.settings.discovery.title', { defaultValue: 'Global marketplace discovery' })}
                      </h2>
                      <p className="mt-1 max-w-2xl text-sm leading-relaxed text-gray-600">
                        {t('dashboard.organization.settings.discovery.description', {
                          defaultValue: 'Opting in allows eligible courses from this organization to be discovered globally. Each course must still be Public and Published separately. Public means anonymous, free curriculum access; Published means the course is released.',
                        })}
                      </p>
                      <p className="mt-2 text-xs font-semibold text-gray-500">
                        {isExploreEnabled
                          ? t('dashboard.organization.settings.discovery.status_on', { defaultValue: 'Discovery is enabled for this organization.' })
                          : t('dashboard.organization.settings.discovery.status_off', { defaultValue: 'Discovery is off. Tenant courses stay out of global discovery.' })}
                      </p>
                    </div>
                  </div>
                  <ConfirmationModal
                    dialogTitle={isExploreEnabled
                      ? t('dashboard.organization.settings.discovery.disable_title', { defaultValue: 'Disable marketplace discovery?' })
                      : t('dashboard.organization.settings.discovery.enable_title', { defaultValue: 'Enable marketplace discovery?' })}
                    confirmationMessage={isExploreEnabled
                      ? t('dashboard.organization.settings.discovery.disable_message', { defaultValue: 'Eligible courses will be removed from global discovery immediately. Direct tenant access is unchanged.' })
                      : t('dashboard.organization.settings.discovery.enable_message', { defaultValue: 'Eligible courses may appear globally only when they are also Public and Published. This does not change either course setting.' })}
                    confirmationButtonText={isExploreEnabled
                      ? t('dashboard.organization.settings.discovery.disable', { defaultValue: 'Disable discovery' })
                      : t('dashboard.organization.settings.discovery.enable', { defaultValue: 'Enable discovery' })}
                    pendingButtonText={t('dashboard.organization.settings.discovery.saving', { defaultValue: 'Saving…' })}
                    functionToExecute={updateMarketplaceDiscovery}
                    status={isExploreEnabled ? 'warning' : 'info'}
                    dialogTrigger={
                      <Button type="button" variant={isExploreEnabled ? 'outline' : 'default'} disabled={isExploreSaving} className="w-full shrink-0 sm:w-auto">
                        {isExploreSaving && <Loader2 className="me-2 h-4 w-4 animate-spin" />}
                        {isExploreEnabled
                          ? t('dashboard.organization.settings.discovery.disable', { defaultValue: 'Disable discovery' })
                          : t('dashboard.organization.settings.discovery.enable', { defaultValue: 'Enable discovery' })}
                      </Button>
                    }
                  />
                </div>
              </section>

              <div className="flex flex-col lg:flex-row lg:space-x-8 mt-0 mx-5 my-5">
                <div className="w-full space-y-6">
                  <div className="space-y-4">
                    <div>
                      <Label htmlFor="name">
                        {t('dashboard.organization.settings.name')}
                        <span className="text-gray-500 text-sm ms-2">
                          ({60 - (values.name?.length || 0)} characters left)
                        </span>
                      </Label>
                      <Input
                        id="name"
                        name="name"
                        value={values.name}
                        onChange={handleChange}
                        placeholder={t('dashboard.organization.settings.name_placeholder')}
                        maxLength={60}
                      />
                      {touched.name && errors.name && (
                        <p className="text-red-500 text-sm mt-1">{errors.name}</p>
                      )}
                    </div>

                    <div>
                      <Label htmlFor="description">
                        {t('dashboard.organization.settings.short_description')}
                        <span className="text-gray-500 text-sm ms-2">
                          ({100 - (values.description?.length || 0)} characters left)
                        </span>
                      </Label>
                      <Input
                        id="description"
                        name="description"
                        value={values.description}
                        onChange={handleChange}
                        placeholder={t('dashboard.organization.settings.short_description_placeholder')}
                        maxLength={100}
                      />
                      {touched.description && errors.description && (
                        <p className="text-red-500 text-sm mt-1">{errors.description}</p>
                      )}
                    </div>

                    <div>
                      <Label htmlFor="label">{t('dashboard.organization.settings.label')}</Label>
                      <Select
                        value={values.label}
                        onValueChange={(value) => setFieldValue('label', value)}
                      >
                        <SelectTrigger>
                          <SelectValue placeholder={t('dashboard.organization.settings.label_placeholder')} />
                        </SelectTrigger>
                        <SelectContent>
                          {ORG_LABELS.map((type) => (
                            <SelectItem key={type.value} value={type.value}>
                              {type.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      {touched.label && errors.label && (
                        <p className="text-red-500 text-sm mt-1">{errors.label}</p>
                      )}
                    </div>

                    <div>
                      <Label htmlFor="about">
                        {t('dashboard.organization.settings.about')}
                        <span className="text-gray-500 text-sm ms-2">
                          ({400 - (values.about?.length || 0)} characters left)
                        </span>
                      </Label>
                      <Textarea
                        id="about"
                        name="about"
                        value={values.about}
                        onChange={handleChange}
                        placeholder={t('dashboard.organization.settings.about_placeholder')}
                        className="min-h-[250px]"
                        maxLength={400}
                      />
                      {touched.about && errors.about && (
                        <p className="text-red-500 text-sm mt-1">{errors.about}</p>
                      )}
                    </div>

                    <div>
                      <Label htmlFor="footerText">
                        {t('dashboard.organization.settings.footer_text')}
                        <span className="text-gray-500 text-sm ms-2">
                          ({100 - (footerText?.length || 0)} characters left)
                        </span>
                      </Label>
                      <Input
                        id="footerText"
                        name="footerText"
                        value={footerText}
                        onChange={(e) => setFooterText(e.target.value)}
                        placeholder={t('dashboard.organization.settings.footer_text_placeholder')}
                        maxLength={100}
                      />
                      <p className="text-gray-500 text-sm mt-1">{t('dashboard.organization.settings.footer_text_desc')}</p>
                    </div>

                    <div>
                      <Label htmlFor="defaultLanguage">
                        {t('dashboard.organization.settings.default_language')}
                      </Label>
                      <Select
                        value={defaultLanguage}
                        onValueChange={setDefaultLanguage}
                      >
                        <SelectTrigger>
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {AVAILABLE_LANGUAGES.map((lang) => (
                            <SelectItem key={lang.code} value={lang.code}>
                              <span className="flex items-center space-x-2">
                                <span className="text-xs font-mono text-gray-400 w-6">{lang.code.toUpperCase()}</span>
                                <span>{lang.nativeName}</span>
                              </span>
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      <p className="text-gray-500 text-sm mt-1">{t('dashboard.organization.settings.default_language_desc')}</p>
                    </div>

                  </div>
                </div>
              </div>
              <div className="flex flex-row-reverse mt-0 mx-5 mb-5">
                <Button 
                  type="submit" 
                  disabled={isSubmitting}
                  className="bg-black text-white hover:bg-black/90"
                >
                  {isSubmitting ? t('dashboard.organization.settings.saving') : t('dashboard.organization.settings.save_changes')}
                </Button>
              </div>
            </div>
          </Form>
        )}
      </Formik>
    </div>
  )
}

export default OrgEditGeneral
