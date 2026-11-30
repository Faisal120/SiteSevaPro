export default function PageHeader({

    title,

    subtitle,

    actions

}) {

    return (

        <div className="ss-page-header">

            <div>

                <h1 className="font-display text-2xl font-extrabold tracking-tight sm:text-3xl">

                    {title}

                </h1>

                {subtitle && <p className="mt-1.5 max-w-3xl text-sm text-slate-500 dark:text-slate-300">

                    {subtitle}

                </p>}

            </div>

            <div className="flex w-full flex-wrap gap-2 sm:w-auto">

                {actions}

            </div>

        </div>

    )

}
